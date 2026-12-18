from __future__ import annotations

import asyncio
import html as html_mod
import json
import re
import time
from typing import Iterable

import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin, urldefrag, urlencode, urlsplit, parse_qsl
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from .utils import canonical_url, clean_text, phone_candidates, asciifold, haversine_km
from .parser import parse_detail, refine_from_rendered_text
from .classify import classify_category, olx_url_cid, is_rental_offer
from .listing_data import entity_coordinates
from .olx_state import geographic_routes, read_public_listing, page_url, ad_identity


_BLOCK_MARKERS = (
    "just a moment", "access denied", "verify you are human", "captcha",
    "robot or human", "are you a robot", "sprawdź, czy jesteś człowiekiem",
)


class Scraper:
    def __init__(self, cfg):
        self.cfg = cfg
        self._blocked_hosts = {}
        self._http = requests.Session()
        self._http.headers.update({
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/152.0 Safari/537.36"
            ),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
            "Accept-Language": "pl-PL,pl;q=0.9,en;q=0.7",
            "Cache-Control": "no-cache",
            "Pragma": "no-cache",
            "Upgrade-Insecure-Requests": "1",
        })

    async def _click_first_text(self, page, texts, timeout=900):
        for txt in texts:
            try:
                loc = page.get_by_text(txt, exact=False).first
                if await loc.count() and await loc.is_visible():
                    await loc.click(timeout=timeout)
                    await page.wait_for_timeout(200)
                    return True
            except Exception:
                pass
        return False

    async def _goto(self, page, url, scroll=False, reveal_phone=False):
        """Navigate without treating DOMContentLoaded timeout as a hard failure.

        OLX/Otodom can keep background requests open or delay DOMContentLoaded on
        datacenter IPs.  The old code discarded the whole page on TimeoutError,
        even when the useful HTML/links had already arrived.  We wait for the
        response commit first and then best-effort for DOM readiness.
        """
        timeout_ms = int(self.cfg["browser"].get("timeout_ms", 20000))
        nav_timeout = min(timeout_ms, int(self.cfg["browser"].get("navigation_commit_timeout_ms", 12000)))
        timed_out = False
        try:
            await page.goto(url, wait_until="commit", timeout=nav_timeout)
        except PlaywrightTimeoutError:
            timed_out = True
        # If commit happened, DOMContentLoaded is only a best-effort extra.
        try:
            await page.wait_for_load_state("domcontentloaded", timeout=4500)
        except Exception:
            pass
        await page.wait_for_timeout(350)
        try:
            html = await page.content()
        except Exception:
            html = ""
        if timed_out and (len(html) < 350 or canonical_url(url,url)!=canonical_url(page.url,page.url)):
            raise PlaywrightTimeoutError(f"navigation timed out before useful HTML: {url}")

        await self._click_first_text(
            page,
            ["Akceptuję wszystkie", "Akceptuj wszystkie", "Zaakceptuj wszystkie", "Zgadzam się", "Akceptuję", "Rozumiem", "Accept all"],
            550,
        )
        try:
            if scroll:
                for _ in range(self.cfg["browser"].get("scroll_rounds", 2)):
                    await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                    await page.wait_for_timeout(280)
                await page.evaluate("window.scrollTo(0, 0)")
            if reveal_phone:
                clicked = await self._click_first_text(
                    page,
                    ["Pokaż numer telefonu", "Pokaż numer", "Pokaż telefon", "Pokaż nr", "Wyświetl numer", "Zadzwoń"],
                    950,
                )
                if not clicked:
                    for sel in [
                        'button:has-text("telefon")', 'button:has-text("numer")', 'a:has-text("telefon")',
                        '[data-testid*="phone"]', '[data-cy*="phone"]', '[class*="phone"] button', '[class*="Phone"] button',
                    ]:
                        try:
                            loc = page.locator(sel).first
                            if await loc.count() and await loc.is_visible():
                                await loc.scroll_into_view_if_needed()
                                await loc.click(timeout=850)
                                clicked = True
                                break
                        except Exception:
                            pass
                if clicked:
                    await page.wait_for_timeout(600)
        except Exception:
            pass
        try:
            return await page.content()
        except Exception:
            return html

    @staticmethod
    def _hint_from_search_url(url: str) -> str:
        return "plot"

    def _http_get_sync(self, url: str):
        host=urlsplit(url).netloc
        if host in self._blocked_hosts:
            return self._blocked_hosts[host],url,'Portal odmówił dostępu. Dalsze próby w tym skanie wstrzymane.'
        timeout_s = float(self.cfg["browser"].get("olx_http_timeout_s",16) if host in {"www.olx.pl","olx.pl"} else self.cfg["browser"].get("http_timeout_s", 12))
        try:
            r = self._http.get(url, timeout=(5, timeout_s), allow_redirects=True)
            if r.status_code in {403,429}: self._blocked_hosts[host]=r.status_code
            return r.status_code, r.url, r.text or ""
        except Exception as e:
            return 0, url, f"__HTTP_ERROR__ {type(e).__name__}: {e}"

    async def _http_get(self, url: str):
        return await asyncio.to_thread(self._http_get_sync, url)

    async def _http_get_retry(self, url: str, attempts: int = 3, delays=(0.0, 1.5, 4.0)):
        """HTTP GET with a small bounded retry policy for transient portal errors."""
        history=[]
        last=(0,url,"")
        attempts=max(1,int(attempts))
        for i in range(attempts):
            if i:
                delay=delays[min(i,len(delays)-1)] if delays else 0
                if delay:
                    await asyncio.sleep(float(delay))
            last=await self._http_get(url)
            status,final_url,html=last
            history.append(status)
            # Retry only transport errors, throttling and server-side failures.
            if status==200:
                break
            if status not in {0,408,425,500,502,503,504}:
                break
        return (*last,history)

    @staticmethod
    def _next_data(html: str):
        if not html or html.startswith("__HTTP_ERROR__"):
            return None
        try:
            soup=BeautifulSoup(html,"lxml")
            tag=soup.find("script",id="__NEXT_DATA__")
            raw=(tag.string or tag.get_text() or "").strip() if tag else ""
            return json.loads(raw) if raw else None
        except Exception:
            return None

    @staticmethod
    def _walk_json(obj):
        stack=[obj]
        while stack:
            x=stack.pop()
            if isinstance(x,dict):
                yield x
                stack.extend(x.values())
            elif isinstance(x,list):
                stack.extend(x)

    @classmethod
    def _otodom_search_items(cls, payload) -> list[dict]:
        """Return Otodom searchAds.items from Next.js payload without hardcoding pageProps depth."""
        if not payload:
            return []
        for d in cls._walk_json(payload):
            search_ads=d.get("searchAds")
            if isinstance(search_ads,dict) and isinstance(search_ads.get("items"),list):
                return [x for x in search_ads["items"] if isinstance(x,dict)]
        return []

    @staticmethod
    def _otodom_item_url(item: dict) -> str | None:
        # Field names changed a few times; accept only canonical Otodom detail URLs.
        for key in ("detailUrl","url","href","canonicalUrl"):
            v=item.get(key)
            if isinstance(v,str) and v:
                if v.startswith("/"):
                    v=urljoin("https://www.otodom.pl",v)
                if re.match(r"https?://(?:www\.)?otodom\.pl/pl/oferta/[^?#]+",v,re.I):
                    return canonical_url(v,v)
        slug=item.get("slug")
        if isinstance(slug,str) and slug.strip():
            slug=slug.strip().strip("/")
            if slug.startswith("pl/oferta/"):
                return canonical_url("https://www.otodom.pl/"+slug,"https://www.otodom.pl/"+slug)
            if "/pl/oferta/" in slug and slug.startswith("http"):
                return canonical_url(slug,slug)
            return canonical_url("https://www.otodom.pl/pl/oferta/"+slug,"https://www.otodom.pl/pl/oferta/"+slug)
        return None

    @staticmethod
    def _merge_otodom_search_item(record: dict, item: dict | None, url: str) -> dict:
        """Fill an incomplete Otodom detail record from its searchAds item.

        Detail pages sometimes return a valid document whose Next payload omits a
        few advert fields.  The search item is part of the same listing response,
        so it is safe only as a fallback for missing values.  It is never used to
        replace fields already parsed from the detail page.
        """
        if not isinstance(item, dict):
            return record
        payload = {'props': {'pageProps': {'ad': item}}}
        html = '<script id="__NEXT_DATA__" type="application/json">' + json.dumps(payload, ensure_ascii=False) + '</script>'
        fallback = parse_detail(html, url, 'Otodom', category_hint='plot')
        for key in (
            'title', 'price', 'area_m2', 'price_m2', 'location',
            'published_text', 'updated_text', 'image_url', 'description',
            '_structured_location', '_structured_region', '_area_source',
        ):
            if record.get(key) in (None, '', [], {}) and fallback.get(key) not in (None, '', [], {}):
                record[key] = fallback[key]
        if fallback.get('title') and (len(record.get('title') or '')<8 or (record.get('title') or '').lower().strip()=='otodom'):
            record['title']=fallback['title']
        if not record.get('_listing_coords'):
            record['_listing_coords'] = fallback.get('_listing_coords') or entity_coordinates([item])
        record['_otodom_search_item'] = True
        return record

    @staticmethod
    def _page_url(url: str, page_no: int) -> str:
        from urllib.parse import urlsplit, parse_qsl, urlencode, urlunsplit
        if page_no <= 1:
            return url
        parts=urlsplit(url)
        q=dict(parse_qsl(parts.query,keep_blank_values=True))
        q["page"]=str(page_no)
        return urlunsplit((parts.scheme,parts.netloc,parts.path,urlencode(q,doseq=True),parts.fragment))

    async def _collect_otodom(self, browser, source, results=None):
        """Dedicated Otodom collector based on Next.js __NEXT_DATA__.

        Search discovery never depends on CSS classes. Detail pages stay HTTP-first and
        reuse the mature generic detail parser, which already understands embedded JSON.
        A single browser search fallback is retained for datacenter responses where the
        server HTML is incomplete, but detail scraping does not fan out Playwright tabs.
        """
        pattern=re.compile(source["detail_regex"],re.I)
        errors=[]
        links=[]
        search_items={}
        statuses=[]
        retry_statuses=[]
        next_data_pages=0
        next_data_items=0
        browser_search_fallbacks=0
        html_discovery_pages=0
        html_discovery_links=0
        max_pages=max(1,int(source.get("max_search_pages",1)))
        attempts=max(1,int(source.get("http_retries",3)))

        for base in source.get("search_urls",[]):
            base_links=set()
            for page_no in range(1,max_pages+1):
                u=self._page_url(base,page_no)
                status,final_url,html,hist=await self._http_get_retry(u,attempts=attempts)
                statuses.append(status);retry_statuses.extend(hist)
                payload=self._next_data(html) if status==200 else None
                items=self._otodom_search_items(payload)
                if payload is not None:
                    next_data_pages += 1
                # Otodom's search payload changes often. Always supplement __NEXT_DATA__
                # with canonical /pl/oferta/ links already present in the HTML. This is
                # intentionally selector-free and survives card/CSS redesigns.
                page_links=[]
                if status==200 and html:
                    try:
                        raw_links,_=self._extract_links_from_html(final_url or u,html,pattern)
                        page_links.extend(raw_links)
                        if raw_links:
                            html_discovery_pages += 1
                            html_discovery_links += len(raw_links)
                    except Exception as e:
                        errors.append(f"{u}: Otodom HTML link discovery {type(e).__name__}: {e}")
                if items:
                    next_data_items += len(items)
                    for item in items:
                        v=self._otodom_item_url(item)
                        if v and pattern.match(v):
                            page_links.append(v)
                            search_items.setdefault(v,item)
                if page_links:
                    fresh=set(page_links)-base_links
                    base_links.update(page_links)
                    links.extend(page_links)
                    if not fresh: break
                    continue
                # The new collector deliberately does not scrape card CSS. One lightweight
                # browser attempt may still expose __NEXT_DATA__ if raw HTTP was challenged.
                if page_no==1 and source.get("browser_search_fallback",True) and status not in {403,429}:
                    context=None
                    try:
                        context=await browser.new_context(locale="pl-PL",user_agent=self._http.headers.get("User-Agent"))
                        page=await context.new_page()
                        rendered=await self._goto(page,u,scroll=False)
                        payload=self._next_data(rendered)
                        bitems=self._otodom_search_items(payload)
                        browser_search_fallbacks += 1
                        if payload is not None: next_data_pages += 1
                        browser_page_links=[]
                        try:
                            hrefs=await self._browser_hrefs(page)
                            for href in hrefs:
                                v=canonical_url(u,href)
                                if pattern.match(v): browser_page_links.append(v)
                        except Exception:
                            pass
                        if bitems:
                            next_data_items += len(bitems)
                            for item in bitems:
                                v=self._otodom_item_url(item)
                                if v and pattern.match(v):
                                    browser_page_links.append(v)
                                    search_items.setdefault(v,item)
                        if browser_page_links:
                            links.extend(browser_page_links)
                            base_links.update(browser_page_links)
                    except Exception as e:
                        errors.append(f"{u}: browser search fallback {type(e).__name__}: {e}")
                    finally:
                        if context is not None:
                            try: await context.close()
                            except Exception: pass
                # If first page has no searchAds, more pages will not help.
                if not base_links or page_no > 1:
                    break

        discovered=list(dict.fromkeys(links))
        links=discovered[:int(source.get("max_detail_pages",80))]
        detail_parallel=max(1,int(source.get("parallel_details",5)))
        detail_timeout=float(source.get("detail_timeout_s",18))
        detail_budget=float(source.get("detail_budget_s",90))
        sem=asyncio.Semaphore(detail_parallel)
        results=[] if results is None else results
        detail_http_statuses=[]
        detail_attempt_statuses=[]
        detail_ok=0
        blocked=0
        failed=[]
        started=asyncio.get_running_loop().time()

        async def one(u):
            nonlocal detail_ok,blocked
            async with sem:
                status,final_url,html,hist=await self._http_get_retry(u,attempts=attempts)
                detail_http_statuses.append(status);detail_attempt_statuses.extend(hist)
                actual=canonical_url(final_url or u,final_url or u)
                item=search_items.get(u) or search_items.get(actual)
                if status!=200 or not pattern.fullmatch(actual) or (len(html)<500 and not item):
                    if len(failed)<4: failed.append({"url":u,"status":status,"reason":"http detail failed"})
                    return
                rec=parse_detail(html,final_url or u,"Otodom",category_hint="plot")
                rec=self._merge_otodom_search_item(rec,item,final_url or u)
                body=rec.get("_body") or ""
                rec["category"]=classify_category(rec.get("title") or "",final_url or u,body,category_hint="plot")
                if body: rec=refine_from_rendered_text(rec,body)
                ok,is_blocked=self._listing_like(rec,body)
                detail_ok += 1
                if is_blocked: blocked += 1
                if ok and rec.get("category") in self.cfg["filters"]["categories"]:
                    results.append(rec)
                elif len(failed)<4:
                    failed.append({"url":u,"status":status,"reason":"not listing-like","title":(rec.get("title") or "")[:140],"text":body[:180]})

        timeout_count=0
        for i in range(0,len(links),detail_parallel):
            elapsed=asyncio.get_running_loop().time()-started
            if elapsed>=detail_budget:
                errors.append(f"Otodom: detail budget {detail_budget:.0f}s exhausted; skipped {len(links)-i}")
                timeout_count += len(links)-i
                break
            batch=[]
            for u in links[i:i+detail_parallel]:
                async def bounded(x=u):
                    nonlocal timeout_count
                    try: await asyncio.wait_for(one(x),timeout=detail_timeout)
                    except asyncio.TimeoutError:
                        timeout_count += 1; errors.append(f"{x}: detail timeout after {detail_timeout:.0f}s")
                    except Exception as e:
                        errors.append(f"{x}: Otodom detail {type(e).__name__}: {e}")
                batch.append(asyncio.create_task(bounded()))
            remaining=max(1.0,detail_budget-(asyncio.get_running_loop().time()-started))
            try:
                done,pending=await asyncio.wait(batch,timeout=remaining)
            except asyncio.CancelledError:
                # Source-level timeout/cancel: retrieve every child task before its page/context
                # is closed, otherwise Playwright reports "Future exception was never retrieved".
                for t in batch:
                    if not t.done():t.cancel()
                await asyncio.gather(*batch,return_exceptions=True)
                raise
            if pending:
                timeout_count += len(pending)+max(0,len(links)-i-len(batch))
                for t in pending:t.cancel()
                await asyncio.gather(*pending,return_exceptions=True)
                errors.append(f"Otodom: detail budget exhausted inside batch; cancelled {len(pending)}")
                break
            print(f"       Otodom: szczegóły {min(i+detail_parallel,len(links))}/{len(links)}",flush=True)

        # Discovery URLs can become stale while the actual search payload and detail
        # pages are healthy.  A 404 from such a guessed or retired route is evidence
        # for diagnostics, it must not invalidate verified records from live pages.
        discovery_ok=bool(next_data_pages or html_discovery_pages or browser_search_fallbacks)
        healthy=bool(links and results and discovery_ok and not errors and not blocked and not timeout_count and all(status==200 for status in detail_http_statuses))
        diag={
            "source":"Otodom",
            "search_pages_ok":next_data_pages,
            "discovered_links":len(discovered),
            "discovered_urls":discovered,
            "detail_limit_skipped":len(discovered)-len(links),
            "detail_pages_ok":len(results),
            "detail_pages_fetched":detail_ok,
            "listing_like":len(results),
            "records":len(results),
            "errors":len(errors),
            "blocked":blocked,
            "failed_samples":failed,
            "healthy":healthy,
            "coverage_complete":False,
            "coverage_note":"Skan limitowany: brak dowodu kompletności; nie wygaszaj nieobecnych ofert.",
            "discovery_methods":(["next-data"] if next_data_pages else []) + (["html-links"] if html_discovery_pages else []) + (["browser-links/next-data"] if browser_search_fallbacks else []),
            "detail_methods":{"http-next-data":detail_ok,"browser":0},
            "http_statuses":statuses[-12:],
            "http_attempt_statuses":retry_statuses[-24:],
            "detail_http_statuses":detail_http_statuses[-12:],
            "detail_attempt_statuses":detail_attempt_statuses[-24:],
            "next_data_pages":next_data_pages,
            "next_data_items":next_data_items,
            "browser_search_fallbacks":browser_search_fallbacks,
            "html_discovery_pages":html_discovery_pages,
            "html_discovery_links":html_discovery_links,
            "detail_timeouts_or_cancelled":timeout_count,
            "collector":"otodom-next-data-html-v2",
        }
        if not links:
            errors.append("Otodom: brak linków ofert z __NEXT_DATA__, HTML i browser fallback")
            diag["errors"]=len(errors)
        return results,errors,diag

    # ------------------------------------------------------------------ OLX
    @staticmethod
    def _olx_api_query_from_search_url(url: str) -> str | None:
        """Best-effort query extraction from an ordinary OLX search URL.

        Examples:
          /nieruchomosci/dzialki/sprzedaz/q-zakliczyn/ -> zakliczyn
          /nieruchomosci/dzialki/zakliczyn/           -> zakliczyn

        Explicit ``api_queries`` in config always win; this helper only keeps the
        collector useful if a search URL is edited later.
        """
        try:
            path=[x for x in urlsplit(url).path.split('/') if x]
        except Exception:
            return None
        for part in reversed(path):
            low=part.lower()
            if low.startswith('q-') and len(part)>2:
                return part[2:].replace('-', ' ').strip()
        generic={
            'nieruchomosci','dzialki','dzialka','sprzedaz','wynajem','oferty',
            'pl','d','oferta','ogloszenia','wszystkie','polska'
        }
        for part in reversed(path):
            low=part.lower().strip()
            if low not in generic and not low.startswith('page') and len(low)>=3:
                return part.replace('-', ' ').strip()
        return None

    @staticmethod
    def _olx_value_text(value) -> str:
        if value is None:
            return ''
        if isinstance(value,(str,int,float)):
            return clean_text(str(value))
        if isinstance(value,list):
            return clean_text(' '.join(Scraper._olx_value_text(x) for x in value))
        if isinstance(value,dict):
            # OLX params commonly use {key, label}. Prefer the human-readable
            # label instead of concatenating it with the machine key (e.g.
            # "3 600 m² 3600"), because that can confuse numeric parsers.
            for k in ('label','value','name','key'):
                v=value.get(k)
                if v not in (None,'',[],{}):
                    t=Scraper._olx_value_text(v)
                    if t: return t
            return ''
        return clean_text(str(value))

    @classmethod
    def _olx_params_lines(cls, offer: dict, plot_context: bool=False) -> list[str]:
        """Normalize OLX parameters without inventing a land category.

        OLX reuses the machine key ``m`` for floor area on flats as well as area on
        land adverts. v1.5.2 renamed every such value to ``Powierzchnia działki``;
        that single label was enough to turn apartments into plots.  Until the offer
        has independently passed the land gate, ``m`` stays neutral.
        """
        lines=[]
        for p in offer.get('params') or []:
            if not isinstance(p,dict):
                continue
            key=clean_text(str(p.get('key') or ''))
            name=clean_text(str(p.get('name') or key or ''))
            val=cls._olx_value_text(p.get('value'))
            if not val:
                # Some snapshots expose label directly on the parameter object.
                val=cls._olx_value_text(p.get('label') or p.get('key'))
            fld=(name+' '+key).lower().replace('ł','l')
            if key=='m':
                label='Powierzchnia działki' if plot_context else 'Powierzchnia'
            elif any(x in fld for x in ('powierzchnia dzialki','powierzchnia gruntu','plot area','land area')):
                label='Powierzchnia działki'
            elif 'powierzch' in fld or 'area' in fld:
                label='Powierzchnia'
            elif 'price' in fld and ('m2' in fld or 'm²' in fld):
                label='Cena za m²'
            else:
                label=name or key
            line=clean_text((label+': '+val) if label and val else (label or val))
            if line and line not in lines:
                lines.append(line)
        return lines

    @classmethod
    def _olx_offer_is_plot(cls, offer: dict) -> bool:
        """Strict OLX land gate. Free-text locality queries must never define category."""
        url=str(offer.get('url') or '')
        cid=olx_url_cid(url)
        # Public OLX real-estate adverts use CID3. A known different CID is a hard
        # reject before any description keyword is inspected (e.g. fishing CID767).
        if cid is not None and cid != 3:
            return False
        # The public search state uses the specific leaf category 24 (land
        # for sale), whereas CID3 is only the broad real-estate URL family.
        category=offer.get('category')
        if isinstance(category,dict) and category.get('id') is not None:
            try:
                if int(category['id']) != 24:
                    return False
            except (ValueError,TypeError):
                return False
        if offer.get('isActive') is False:
            return False
        title=clean_text(str(offer.get('title') or ''))
        params_lines=cls._olx_params_lines(offer,plot_context=False)
        params=' '.join(params_lines)
        pf=asciifold(params)
        # Apartment/building attributes are a hard category contradiction. They are
        # much stronger than the broad OLX real-estate CID3 or a locality search.
        if any(x in pf for x in ('liczba pokoi','rodzaj zabudowy','poziom:','pietro:','umeblowane:','czynsz:')):
            return False
        # Title + structured OLX parameters are trusted. Description is intentionally
        # excluded: phrases such as "wędkarstwo gruntowe" / "słona woda" caused
        # the old false positives.
        return (isinstance(category,dict) and str(category.get('id'))=='24') or classify_category(title,url,params,category_hint=None)=='plot'

    @staticmethod
    def _olx_offer_geo(offer: dict):
        """Extract OLX structured map coordinates without using prose/geocoding."""
        def pair(obj):
            if not isinstance(obj,dict): return None
            lat=obj.get('lat',obj.get('latitude'))
            lon=obj.get('lon',obj.get('lng',obj.get('longitude')))
            try:
                lat=float(lat);lon=float(lon)
                if 48.0<lat<55.5 and 13.0<lon<24.8:return lat,lon
            except Exception: pass
            return None
        for key in ('map','geo','coordinates','location'):
            obj=offer.get(key)
            got=pair(obj)
            if got:return got
            if isinstance(obj,dict):
                for sub in ('map','geo','coordinates'):
                    got=pair(obj.get(sub))
                    if got:return got
        return pair(offer)

    @classmethod
    def _olx_offer_is_rental(cls, offer: dict) -> bool:
        params=' '.join(cls._olx_params_lines(offer))
        price=offer.get('price') or {}
        price_label=cls._olx_value_text(price.get('label') if isinstance(price,dict) else '')
        raw_desc=str(offer.get('description') or '')
        desc=clean_text(BeautifulSoup(raw_desc,'lxml').get_text(' ',strip=True))
        return is_rental_offer(str(offer.get('title') or ''),desc,params+' '+price_label,str(offer.get('url') or ''))

    @classmethod
    def _olx_record_from_api(cls, offer: dict) -> dict | None:
        """Turn one public /api/v1/offers item into the normal Property Radar record.

        OLX search JSON already contains the full description, price, location,
        timestamps, photos and category attributes.  Feeding a compact synthetic
        listing document through ``parse_detail`` lets us reuse the battle-tested
        area/ppm/planning/parcel parser without opening a browser tab per advert.
        """
        if not isinstance(offer,dict) or not cls._olx_offer_is_plot(offer) or cls._olx_offer_is_rental(offer):
            return None
        url=canonical_url(str(offer.get('url') or ''),str(offer.get('url') or ''))
        if not url:
            return None
        title=clean_text(str(offer.get('title') or ''))
        raw_desc=str(offer.get('description') or '')
        desc=clean_text(BeautifulSoup(raw_desc,'lxml').get_text(' ',strip=True))
        location=offer.get('location') or {}
        city=''
        region=''
        def _loc_name(v):
            if isinstance(v,dict):
                return clean_text(str(v.get('name') or v.get('label') or v.get('value') or ''))
            if isinstance(v,str):
                return clean_text(v)
            return ''
        if isinstance(location,dict):
            city=_loc_name(location.get('city') or location.get('city_name') or location.get('cityName'))
            region=_loc_name(location.get('region') or location.get('region_name') or location.get('regionName'))
            if not city:
                city=_loc_name(location.get('locality') or location.get('place'))
        city=city or _loc_name(offer.get('city') or offer.get('city_name') or offer.get('cityName'))
        region=region or _loc_name(offer.get('region') or offer.get('region_name') or offer.get('regionName'))
        geo=cls._olx_offer_geo(offer)
        price_obj=offer.get('price') or offer.get('price_label') or {}
        price_value=None
        price_label=''
        if isinstance(price_obj,dict):
            try:
                regular=price_obj.get('regularPrice') or {}
                v=price_obj.get('value',regular.get('value') if isinstance(regular,dict) else None)
                currency=regular.get('currencyCode','PLN') if isinstance(regular,dict) else 'PLN'
                if v is not None and currency=='PLN': price_value=float(v)
            except Exception:
                price_value=None
            price_label=clean_text(str(price_obj.get('label') or price_obj.get('displayValue') or ''))
        elif isinstance(price_obj,(int,float)):
            price_value=float(price_obj)
        params_lines=cls._olx_params_lines(offer,plot_context=True)
        created=clean_text(str(offer.get('created_time') or offer.get('createdTime') or ''))
        refreshed=clean_text(str(offer.get('last_refresh_time') or offer.get('lastRefreshTime') or offer.get('pushup_time') or offer.get('pushupTime') or ''))
        photo=''
        photos=offer.get('photos') or []
        if isinstance(photos,list) and photos:
            first=photos[0]
            if isinstance(first,dict): first=first.get('link') or first.get('url') or first.get('photo')
            if isinstance(first,str):
                photo=first.replace('{width}','1200').replace('{height}','900')
        # JSON-LD supplies the most reliable locality/price/date fields to parse_detail.
        jsonld={
            '@context':'https://schema.org', '@type':'Offer', 'name':title,
            'description':desc, 'datePublished':created or None,
            'dateModified':refreshed or None,
            'address':{'@type':'PostalAddress','addressLocality':city,'addressRegion':region},
        }
        if price_value is not None and price_value>0:
            jsonld['offers']={'@type':'Offer','price':price_value,'priceCurrency':'PLN'}
        main_lines=[title]
        if price_label: main_lines.append('Cena: '+price_label)
        elif price_value is not None and price_value>0: main_lines.append(f'Cena: {price_value:g} zł')
        if city: main_lines.append('Lokalizacja: '+city)
        if region: main_lines.append('Region: '+region)
        main_lines.extend(params_lines)
        if created: main_lines.append('Dodane: '+created)
        if refreshed: main_lines.append('Odświeżono: '+refreshed)
        if desc: main_lines.append('Opis: '+desc)
        meta_price=(f'<meta property="product:price:amount" content="{price_value:g}">' if price_value and price_value>0 else '')
        meta_image=(f'<meta property="og:image" content="{html_mod.escape(photo,quote=True)}">' if photo else '')
        html=(
            '<html><head>'
            f'<meta property="og:title" content="{html_mod.escape(title,quote=True)}">'
            f'<meta property="og:description" content="{html_mod.escape(desc,quote=True)}">'
            +meta_price+meta_image+
            '<script type="application/ld+json">'+json.dumps(jsonld,ensure_ascii=False)+'</script>'
            '<script type="application/json">'+json.dumps(offer,ensure_ascii=False)+'</script>'
            '</head><body><main><h1>'+html_mod.escape(title)+'</h1><div>'+
            html_mod.escape('\n'.join(main_lines)).replace('\n','<br>')+
            '</div></main></body></html>'
        )
        rec=parse_detail(html,url,'OLX',category_hint='plot')
        rec['category']='plot' if cls._olx_offer_is_plot(offer) else classify_category(rec.get('title') or '',url,' '.join(params_lines),category_hint=None)
        if city:
            # A specific OLX API city is authoritative. Generic Zakliczyn is allowed
            # to be refined by a more specific village in the title (e.g. Lusławice).
            rec['_olx_structured_city']=city
            rec['_olx_region']=region
            if asciifold(city) not in {'zakliczyn','gmina zakliczyn'}:
                rec['location']=city
                rec['location_confidence']='olx-api-structured'
            else:
                rec['location_confidence']=rec.get('location_confidence') or 'olx-api-generic'
        if geo:
            rec['_olx_structured_lat']=geo[0]; rec['_olx_structured_lon']=geo[1]
            rec['lat']=geo[0];rec['lon']=geo[1]
        rec['_transaction_type']='sale'
        if photo and not rec.get('image_url'): rec['image_url']=photo
        status=clean_text(str(offer.get('status') or '')).lower()
        if status and status not in {'active','new'}:
            rec['source_status']='archived'
            rec['archive_reason']='OLX API status: '+status
        return rec

    def _http_json_get_sync(self, url: str):
        host=urlsplit(url).netloc
        if host in self._blocked_hosts:
            return self._blocked_hosts[host],url,None,'Portal odmówił dostępu. Dalsze próby w tym skanie wstrzymane.'
        timeout_s=float(self.cfg['browser'].get('olx_http_timeout_s',16))
        try:
            r=self._http.get(
                url, timeout=(5,timeout_s), allow_redirects=True,
                headers={'Accept':'application/json','Referer':'https://www.olx.pl/'},
            )
            text=r.text or ''
            if r.status_code in {403,429}: self._blocked_hosts[host]=r.status_code
            data=None
            if r.status_code==200:
                try: data=r.json()
                except Exception:
                    try: data=json.loads(text)
                    except Exception: data=None
            return r.status_code,r.url,data,text
        except Exception as e:
            return 0,url,None,f'__HTTP_ERROR__ {type(e).__name__}: {e}'

    async def _http_json_get_retry(self, url: str, attempts: int=3, delays=(0.0,1.5,4.0)):
        history=[];last=(0,url,None,'')
        attempts=max(1,int(attempts))
        for i in range(attempts):
            if i:
                delay=delays[min(i,len(delays)-1)] if delays else 0
                if delay: await asyncio.sleep(float(delay))
            last=await asyncio.to_thread(self._http_json_get_sync,url)
            status=last[0];history.append(status)
            if status==200: break
            if status not in {0,408,425,500,502,503,504}: break
        return (*last,history)

    async def _collect_olx(self, browser, source, results=None):
        """Dedicated OLX collector: public JSON API first, HTML only as a bounded fallback.

        The public search endpoint is the same one used by OLX's web application and
        contemporary monitors.  It gives us full descriptions and structured params,
        so the normal path opens zero Playwright detail tabs.  This is intentionally
        different from the old generic collector that could burn the whole source
        budget on GitHub runners when ordinary OLX pages returned 403/challenges.
        """
        pattern=re.compile(source['detail_regex'],re.I)
        errors=[];warnings=[];results=[] if results is None else results;seen_urls=set();failed=[]
        api_statuses=[];api_attempt_statuses=[];api_items=0;api_plot_items=0
        api_pages_ok=0;api_parse_failures=0;api_records_ok=0;api_fail_fast=None
        api_completed_queries=set();browser_completed_queries=set();api_failed_queries=[]
        html_statuses=[];html_links=[];fallback_detail_statuses=[]
        browser_api_pages_ok=0;browser_api_statuses=[];browser_links=[];browser_detail_ok=0
        browser_geo_context=[]
        attempts=max(1,int(source.get('http_retries',3)))
        limit=max(1,min(50,int(source.get('api_limit',50))))
        api_pages=max(1,int(source.get('api_pages',2)))
        browser_first=bool(source.get('browser_first',False))
        api_deadline=time.monotonic()+self.source_timeout(source)*0.6

        queries=[]
        for q in source.get('api_queries') or []:
            q=clean_text(str(q))
            if q: queries.append(q)
        # Keep OLX discovery synchronized with the same target-area database used by
        # validation. Adding/removing a locality in config cannot silently leave OLX
        # querying a stale hard-coded list.
        if source.get('query_from_area_registry',True):
            area_cfg=self.cfg.get('area') or {}
            candidates=(area_cfg.get('discovery_localities') or
                        (list(area_cfg.get('primary_localities') or []) + list(area_cfg.get('nearby_localities') or [])))
            for q in candidates:
                q=clean_text(str(q))
                if q: queries.append(q)
        if not queries:
            for u in source.get('search_urls',[]):
                q=self._olx_api_query_from_search_url(u)
                if q: queries.append(q)
        queries=list(dict.fromkeys(queries)) or ['zakliczyn']

        def consume_payload(payload):
            """Consume one OLX search JSON payload and append valid plot records."""
            stats={'items':0,'plot':0,'parse_failures':0,'records':0}
            if not isinstance(payload,dict):
                return stats
            data=payload.get('data') or []
            if isinstance(data,dict):
                data=data.get('offers') or data.get('items') or []
            if not isinstance(data,list):
                data=[]
            stats['items']=len(data)
            for offer in data:
                if not isinstance(offer,dict):
                    continue
                url=canonical_url(str(offer.get('url') or ''),str(offer.get('url') or ''))
                if not url or not pattern.match(url) or url in seen_urls:
                    continue
                if not self._olx_offer_is_plot(offer) or self._olx_offer_is_rental(offer):
                    continue
                stats['plot']+=1
                try:
                    rec=self._olx_record_from_api(offer)
                except Exception as e:
                    stats['parse_failures']+=1
                    if len(failed)<4:
                        failed.append({'url':url,'status':200,'reason':f'api parse {type(e).__name__}: {e}'})
                    continue
                if rec and rec.get('category') in self.cfg['filters']['categories']:
                    seen_urls.add(url);results.append(rec);stats['records']+=1
            return stats

        def api_url_for(query,page_no=0):
            params=[('limit',str(limit)),('offset',str(page_no*limit)),('query',query)]
            if source.get('api_sort_by','created_at:desc'):
                params.append(('sort_by',str(source.get('api_sort_by','created_at:desc'))))
            if source.get('api_category_id') is not None:
                params.append(('category_id',str(source['api_category_id'])))
            if source.get('api_city_id') is not None:
                params.append(('city_id',str(source['api_city_id'])))
            if source.get('api_region_id') is not None:
                params.append(('region_id',str(source['api_region_id'])))
            # Values captured from OLX's own geo encoder are used only for the
            # matching locality. A Zakliczyn city id must never be attached to
            # every target village, as that would silently hide their offers.
            location_filters=(source.get('api_location_by_query') or {}).get(query) or {}
            for key in ('city_id','region_id','distance'):
                if location_filters.get(key) is not None:
                    params.append((key,str(location_filters[key])))
            for k,v in (source.get('api_filters') or {}).items():
                if isinstance(v,list):
                    for x in v: params.append((str(k),str(x)))
                elif v is not None:
                    params.append((str(k),str(v)))
            return 'https://www.olx.pl/api/v1/offers/?'+urlencode(params,doseq=True)

        stop_api=False
        consecutive_transport_failures=0
        for query in ([] if browser_first else queries):
            if stop_api or time.monotonic()>=api_deadline: break
            for page_no in range(api_pages):
                if time.monotonic()>=api_deadline: break
                # Sorting/category/location parameters are built in one place so the
                # same request can be retried inside a real browser session if the
                # GitHub runner's bare HTTP request gets a 403.
                api_url=api_url_for(query,page_no)
                status,final_url,payload,text,hist=await self._http_json_get_retry(api_url,attempts=attempts)
                api_statuses.append(status);api_attempt_statuses.extend(hist)
                if status!=200 or not isinstance(payload,dict):
                    if len(failed)<4:
                        failed.append({'url':api_url,'status':status,'reason':'api search failed','text':text[:160]})
                    if page_no==0:
                        api_failed_queries.append(query)
                        # A bare requests call is regularly refused by OLX while the
                        # public site itself serves the same endpoint in a normal
                        # browser session. Preserve the fact without treating the
                        # compliant browser-session recovery as a failed source.
                        target=warnings if status in {403,429} else errors
                        target.append(f'OLX API query={query!r}: HTTP {status or "transport"}')
                    # A completed retry sequence ending in 403/429 is almost always
                    # endpoint/IP-wide rather than query-specific. Do not repeat the
                    # same doomed request for every locality and burn the 150 s source
                    # budget. Transport failures get one extra locality as a sanity check.
                    if status in {403,429}:
                        api_fail_fast=f'HTTP {status} after retries'; stop_api=True
                    elif status==0:
                        consecutive_transport_failures += 1
                        if consecutive_transport_failures>=2:
                            api_fail_fast='2 consecutive transport failures'; stop_api=True
                    break
                consecutive_transport_failures=0
                stats=consume_payload(payload)
                api_pages_ok += 1;api_items += stats['items'];api_plot_items += stats['plot']
                api_parse_failures += stats['parse_failures'];api_records_ok += stats['records']
                if stats['items']<limit or page_no==api_pages-1:
                    api_completed_queries.add(query)
                    break

        # Any query not completed over bare HTTP must be retried in the browser session.
        # v1.5.1 only retried the first four queries and only when *zero* API records
        # were found, so a partial OLX block silently dropped Lusławice/Borowa/etc.
        unresolved_queries=queries if browser_first else [q for q in queries if q not in api_completed_queries]

        # Optional supplement: ordinary category/location page can expose nearby offers
        # that do not literally contain the query word.  It is HTTP-only and tightly
        # bounded; a 403 here no longer causes Playwright timeouts or kills API results.
        if not browser_first and source.get('html_supplement',True):
            for search_url in source.get('search_urls',[]):
                links,statuses=await self._discover_http(search_url,pattern,int(source.get('html_search_pages',1)),'OLX')
                html_statuses.extend(statuses)
                html_links.extend(x for x in links if x not in seen_urls)
        html_links=list(dict.fromkeys(html_links))[:int(source.get('fallback_detail_pages',20))]

        # GitHub-hosted IPs are sometimes rejected by OLX with HTTP 403 even though the
        # public site and /api/v1/offers are healthy. Do one normal browser-session
        # fallback: load the actual OLX result page, capture the JSON requests made by
        # OLX itself, and only if that yields nothing use the rendered offer links.
        # No CAPTCHA solving/stealth/proxying is used; a real challenge remains a block.
        # api_fail_fast stops only further *bare HTTP* retries. It must NOT disable
        # the browser-session fallback: a 403/429 from GitHub's requests client is
        # exactly the case this fallback exists to recover from.
        if (unresolved_queries or not results or source.get('html_supplement',True)) and source.get('browser_session_fallback',True) and browser is not None:
            context=None
            response_tasks=[]
            captured=[]
            try:
                context=await browser.new_context(
                    locale='pl-PL',
                    user_agent=(
                        'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
                        'AppleWebKit/537.36 (KHTML, like Gecko) Chrome/152.0 Safari/537.36'
                    ),
                    viewport={'width':1440,'height':1000},
                    extra_http_headers={'Accept-Language':'pl-PL,pl;q=0.9,en;q=0.7'},
                )
                page=await context.new_page()

                async def capture_response(resp):
                    if '/api/v1/geo-encoder/cities/' in resp.url:
                        if resp.status == 200:
                            try:
                                city=await resp.json()
                                if isinstance(city,dict):
                                    browser_geo_context.append({key:city.get(key) for key in ('id','region_id','name','county','municipality','latitude','longitude','radius')})
                            except Exception:
                                pass
                        return
                    if '/api/v1/offers/' not in resp.url:
                        return
                    browser_api_statuses.append(resp.status)
                    if resp.status!=200:
                        return
                    try:
                        payload=await resp.json()
                        if isinstance(payload,dict):
                            captured.append(payload)
                    except Exception:
                        pass

                def on_response(resp):
                    if '/api/v1/offers/' in resp.url or '/api/v1/geo-encoder/cities/' in resp.url:
                        t=asyncio.create_task(capture_response(resp))
                        response_tasks.append(t)

                page.on('response',on_response)
                search_urls=source.get('search_urls',[])[:2]
                for search_url in search_urls:
                    try:
                        await self._goto(page,search_url,scroll=True,reveal_phone=False)
                        await page.wait_for_timeout(900)
                        visible=clean_text(await page.locator('body').inner_text(timeout=1800))
                        if any(m in visible.lower() for m in _BLOCK_MARKERS):
                            errors.append(f'OLX browser fallback blocked on {search_url}')
                            continue
                        for href in await self._browser_hrefs(page):
                            u=canonical_url(search_url,href)
                            if pattern.match(u) and u not in seen_urls:
                                browser_links.append(u)
                    except Exception as e:
                        errors.append(f'OLX browser search {type(e).__name__}: {e}')
                if response_tasks:
                    await asyncio.gather(*response_tasks,return_exceptions=True)
                page.remove_listener("response",on_response)
                for payload in captured:
                    stats=consume_payload(payload)
                    browser_api_pages_ok += 1
                    api_items += stats['items'];api_plot_items += stats['plot']
                    api_parse_failures += stats['parse_failures'];api_records_ok += stats['records']

                # Retry every unresolved locality through the same-origin browser session.
                # This supplements partial HTTP success too; finding one Zakliczyn record must
                # never suppress later Lusławice/Wesołów/Borowa queries.
                browser_queries=unresolved_queries or ([] if results else queries)
                browser_api_blocked=False
                for query in browser_queries:
                    if browser_api_blocked or time.monotonic()>=api_deadline: break
                    for page_no in range(api_pages):
                        if time.monotonic()>=api_deadline: break
                        try:
                            u=api_url_for(query,page_no)
                            out=await asyncio.wait_for(page.evaluate("""async (u) => {
                                try { const r=await fetch(u,{headers:{'Accept':'application/json'}});
                                      return {status:r.status,text:await r.text()}; }
                                catch(e) { return {status:0,text:String(e)}; }
                            }""",u),timeout=max(0.1,min(float(source.get("api_request_timeout_s",12)),api_deadline-time.monotonic())))
                            st=int((out or {}).get('status') or 0);browser_api_statuses.append(st)
                            if st!=200:
                                browser_api_blocked=st in {403,429}
                                break
                            payload=json.loads((out or {}).get('text') or '{}')
                            stats=consume_payload(payload);browser_api_pages_ok += 1
                            api_items += stats['items'];api_plot_items += stats['plot']
                            api_parse_failures += stats['parse_failures'];api_records_ok += stats['records']
                            if stats['items'] < limit:
                                browser_completed_queries.add(query)
                                break
                            if page_no == api_pages-1:
                                browser_completed_queries.add(query)
                        except Exception as e:
                            if len(failed)<4: failed.append({'url':'browser-api','status':0,'reason':f'{type(e).__name__}: {e}'})
                            break

                # Last self-contained fallback: rendered OLX result links, with a small
                # browser detail cap. This is intentionally bounded so OLX cannot consume
                # the whole scan budget.
                if browser_links and (not results or source.get("html_supplement",True)):
                    browser_links=[u for u in dict.fromkeys(browser_links) if u not in seen_urls][:int(source.get('browser_fallback_detail_pages',15))]
                    bsem=asyncio.Semaphore(3)
                    async def browser_detail(u):
                        nonlocal browser_detail_ok
                        async with bsem:
                            p2=await context.new_page()
                            try:
                                await self._goto(p2,u,scroll=False,reveal_phone=False)
                                html=await p2.content();actual=p2.url or u
                                cid=olx_url_cid(actual or u)
                                if cid is not None and cid != 3:
                                    return
                                rec=parse_detail(html,actual,'OLX',category_hint='plot')
                                try: vis=await p2.locator('body').inner_text(timeout=1500)
                                except Exception: vis=''
                                if vis:
                                    rec=refine_from_rendered_text(rec,rec.get('_body') or vis)
                                rec['category']=classify_category(rec.get('title') or '',actual or u,rec.get('_body') or vis,category_hint=None)
                                if is_rental_offer(rec.get('title') or '',rec.get('_body') or vis,'',actual or u): return
                                ok,blocked=self._listing_like(rec,vis)
                                if ok and not blocked and pattern.fullmatch(rec.get("canonical_url") or "") and rec.get('category') in self.cfg['filters']['categories']:
                                    cu=rec.get('canonical_url') or u
                                    if cu not in seen_urls:
                                        seen_urls.add(cu);results.append(rec);browser_detail_ok += 1
                            except Exception as e:
                                errors.append(f'{u}: OLX browser detail {type(e).__name__}: {e}')
                            finally:
                                try:
                                    if not p2.is_closed(): await p2.close()
                                except Exception: pass
                    parallel=3
                    for i in range(0,len(browser_links),parallel):
                        async def bounded_browser_detail(u):
                            try:
                                await asyncio.wait_for(browser_detail(u),timeout=float(source.get("detail_timeout_s",30)))
                            except asyncio.TimeoutError:
                                errors.append(f"{u}: OLX browser detail timeout")
                        await asyncio.gather(*(bounded_browser_detail(u) for u in browser_links[i:i+parallel]))
            except Exception as e:
                errors.append(f'OLX browser-session fallback {type(e).__name__}: {e}')
            finally:
                if response_tasks:
                    await asyncio.gather(*response_tasks,return_exceptions=True)
                if context is not None:
                    try: await context.close()
                    except Exception: pass

        sem=asyncio.Semaphore(max(1,int(source.get('parallel_details',5))))
        detail_timeout=float(source.get('detail_timeout_s',18))
        async def fallback_detail(u):
            async with sem:
                cid=olx_url_cid(u)
                if cid is not None and cid != 3:
                    return
                status,final_url,html,hist=await self._http_get_retry(u,attempts=min(attempts,2))
                fallback_detail_statuses.append(status)
                if status!=200 or len(html)<500 or not pattern.fullmatch(canonical_url(final_url or u,final_url or u)): return
                rec=parse_detail(html,final_url or u,'OLX',category_hint='plot')
                body=rec.get('_body') or ''
                rec['category']=classify_category(rec.get('title') or '',final_url or u,body,category_hint=None)
                if is_rental_offer(rec.get('title') or '',body,'',final_url or u): return
                if body: rec=refine_from_rendered_text(rec,body)
                ok,blocked=self._listing_like(rec,body)
                if ok and not blocked and rec.get('category') in self.cfg['filters']['categories']:
                    seen_urls.add(rec.get('canonical_url') or u);results.append(rec)
                elif len(failed)<4:
                    failed.append({'url':u,'status':status,'reason':'html fallback not listing-like','title':(rec.get('title') or '')[:120]})

        if not browser_first and html_links:
            async def bounded(u):
                try: await asyncio.wait_for(fallback_detail(u),timeout=detail_timeout)
                except asyncio.TimeoutError: errors.append(f'{u}: OLX HTTP fallback detail timeout after {detail_timeout:.0f}s')
                except Exception as e: errors.append(f'{u}: OLX HTTP fallback detail {type(e).__name__}: {e}')
            parallel=max(1,int(source.get('parallel_details',5)))
            pending=[u for u in html_links if u not in seen_urls]
            for i in range(0,len(pending),parallel):
                await asyncio.gather(*(bounded(u) for u in pending[i:i+parallel]))

        # De-dupe because an offer may appear in both API query and nearby HTML supplement.
        unique={}
        for rec in results:
            if rec and rec.get('canonical_url'): unique[rec['canonical_url']]=rec
        results[:]=list(unique.values())
        unresolved_after_browser=[q for q in queries if q not in api_completed_queries and q not in browser_completed_queries]
        browser_recovered=bool(browser_api_pages_ok and any(status==200 for status in browser_api_statuses) and not unresolved_after_browser)
        http_complete=bool(api_pages_ok and not unresolved_after_browser and not api_fail_fast)
        # Browser recovery is accepted only when it is the portal's ordinary
        # same-origin session, produces valid records and did not meet a block or
        # parser error. It does not make the scan complete for expiry purposes.
        healthy=bool(results and not errors and not api_parse_failures and (http_complete or browser_recovered))
        diag={
            'source':'OLX','search_pages_ok':api_pages_ok + sum(1 for x in html_statuses if x==200),
            'discovered_links':len(set(seen_urls)|set(html_links)|set(browser_links)),'detail_pages_ok':len(results),
            'detail_pages_fetched':len(results),'listing_like':len(results),'records':len(results),
            # In browser-first mode only actual browser-session blocks count. We
            # intentionally did not make a bare request, so a blocked counter must
            # not be inherited from an unavailable alternate transport.
            'errors':len(errors),'warnings':warnings[-8:],'blocked':sum(1 for x in (browser_api_statuses if browser_first else api_statuses+html_statuses+fallback_detail_statuses+browser_api_statuses) if x==403),
            'failed_samples':failed,'healthy':healthy,
            'coverage_complete':False,
            'coverage_note':'Skan limitowany: brak dowodu kompletności; nie wygaszaj nieobecnych ofert.',
            'discovery_methods':(['olx-api-v1'] if api_pages_ok else []) + (['olx-browser-session'] if (browser_api_pages_ok or browser_links) else []) + (['html-supplement'] if html_links else []),
            'detail_methods':{'api-records':api_records_ok,'browser-detail':browser_detail_ok,'http-fallback':max(0,len(results)-api_records_ok-browser_detail_ok)},
            'http_statuses':html_statuses[-12:],'api_statuses':api_statuses[-12:],
            'api_attempt_statuses':api_attempt_statuses[-24:],'fallback_detail_statuses':fallback_detail_statuses[-12:],
            'api_pages_ok':api_pages_ok,'api_items':api_items,'api_plot_items':api_plot_items,
            'api_parse_failures':api_parse_failures,'api_records_ok':api_records_ok,'api_queries':queries,
            'api_location_by_query':source.get('api_location_by_query') or {},
            'api_unresolved_queries':unresolved_after_browser,'api_failed_queries':list(dict.fromkeys(api_failed_queries)),
            'browser_completed_queries':len(browser_completed_queries),
            'api_fail_fast':api_fail_fast,'browser_recovered':browser_recovered,'browser_api_pages_ok':browser_api_pages_ok,
            'browser_api_statuses':browser_api_statuses[-12:],'browser_links':len(browser_links),
            'browser_geo_context':list({json.dumps(city,sort_keys=True):city for city in browser_geo_context}.values())[:4],
            'html_supplement_links':len(html_links),'collector':'olx-browser-first-v1' if browser_first else 'olx-public-api-v3-all-query-fallback',
            'detail_timeouts_or_cancelled':sum(1 for e in errors if 'timeout' in e.lower()),
        }
        if not results:
            errors.append('OLX: brak rekordów z publicznego /api/v1/offers i fallbacku HTML')
            diag['errors']=len(errors)
        return results,errors,diag

    @staticmethod
    def _navigation_url(base_url: str, href: str) -> str:
        """URL for pagination/navigation: preserve query string, drop only fragment."""
        u = urljoin(base_url, href or "")
        u, _ = urldefrag(u)
        return u

    @staticmethod
    def _extract_links_from_html(base_url: str, html: str, pattern: re.Pattern) -> tuple[list[str], str | None]:
        if not html or html.startswith("__HTTP_ERROR__"):
            return [], None
        soup = BeautifulSoup(html, "lxml")
        out = []
        for a in soup.select("a[href]"):
            href = canonical_url(base_url, a.get("href") or "")
            if href and pattern.fullmatch(href):
                out.append(href)
        # de-dupe, keep DOM order
        out = list(dict.fromkeys(out))
        nxt = None
        for a in list(soup.select('a[rel="next"][href], a[data-testid="pagination-forward"][href]')) + list(soup.select('a[href]')):
            txt = clean_text(a.get_text(" ", strip=True)).lower()
            rel = " ".join(a.get("rel") or []).lower()
            if "next" in rel or a.get("data-testid") == "pagination-forward" or txt in {"następna", "dalej", "next", ">", "›", "»"}:
                href = Scraper._navigation_url(base_url, a.get("href") or "")
                if href:
                    nxt = href
                    break
        if nxt is None:
            # Compact OLX pagination sometimes has only numbered anchors.
            pager = soup.select_one('[data-testid="pagination-wrapper"]')
            if pager:
                selected = pager.select_one('[aria-current="page"]')
                current = clean_text(selected.get_text(" ",strip=True)) if selected else ""
                if current.isdigit():
                    for anchor in pager.select('a[href]'):
                        if clean_text(anchor.get_text(" ",strip=True)) == str(int(current)+1):
                            nxt = Scraper._navigation_url(base_url,anchor["href"])
                            break
        return out, nxt

    @staticmethod
    def _source_filter_discovery(source_name: str, html: str, links: list[str]) -> list[str]:
        """Portal-specific cleanup of search-page links.

        A declared zero-result Tabelaofert page is not a collection of offers.
        Nonzero totals cannot be used to slice unrelated DOM positions: cards,
        recommendations and navigation may be interleaved.
        """
        if source_name == "OLX":
            return [link for link in links if olx_url_cid(link) in {3, None}]
        if source_name == "Lento" and html:
            # Search DOM has actual cards and advert links reused in locality
            # dropdowns. Prefer card links, with nationwide promo cards last.
            soup=BeautifulSoup(html,"lxml")
            organic=[];promoted=[]
            for card in soup.select(".tablelist-tr"):
                bucket=promoted if "tablelist-tr-promo" in (card.get("class") or []) else organic
                for anchor in card.select(".desc-list-row a[href]"):
                    href=anchor.get("href") or ""
                    for link in links:
                        if href.startswith(("http://","https://")):
                            matches=canonical_url(href,href)==link
                        else:
                            matches=urlsplit(link).path==urlsplit(href).path
                        if matches: bucket.append(link)
            card_links=list(dict.fromkeys(organic+promoted))
            if card_links:
                return card_links
        if source_name == "Tabelaofert" and html:
            try:
                text=clean_text(BeautifulSoup(html,"lxml").get_text(" ",strip=True))
                m=re.search(r"Znaleziono\s+(\d+)\s+ofert",text,re.I)
                if m:
                    n=max(0,int(m.group(1)))
                    if n == 0:
                        return []
            except Exception:
                pass
        return links

    async def _discover_http(self, start_url: str, pattern: re.Pattern, max_pages: int, source_name: str = "", deadline=None):
        current = start_url
        seen = set()
        found = []
        statuses = []
        for _ in range(max_pages):
            if not current or current in seen:
                break
            seen.add(current)
            try:
                remaining=deadline-time.monotonic() if deadline is not None else 30
                if remaining <= 0: break
                status, final_url, html, _ = await asyncio.wait_for(
                    self._http_get_retry(current,attempts=2,delays=(0,0.5)),timeout=remaining)
            except asyncio.TimeoutError:
                statuses.append(0)
                break
            statuses.append(status)
            if status != 200:
                break
            links, nxt = self._extract_links_from_html(final_url, html, pattern)
            links = self._source_filter_discovery(source_name, html, links)
            fresh=set(links)-set(found)
            found.extend(links)
            if not nxt or not fresh or urlsplit(nxt).netloc!=urlsplit(final_url).netloc:
                break
            current = nxt
        return list(dict.fromkeys(found)), statuses

    async def _browser_hrefs(self, page) -> list[str]:
        try:
            return await page.locator("a[href]").evaluate_all("els => els.map(e => e.href)")
        except Exception:
            return []

    @staticmethod
    def _listing_like(rec: dict, visible: str = "") -> tuple[bool, bool]:
        block_text = ((rec.get("title") or "") + " " + (visible or rec.get("_body") or "")[:2500]).lower()
        blocked = any(x in block_text for x in _BLOCK_MARKERS)
        ok = bool(rec.get("title")) and (rec.get("price") is not None or rec.get("area_m2") is not None) and not blocked
        return ok, blocked

    async def _parse_http_detail(self, u: str, source_name: str, hint: str):
        urls = [u]
        if source_name == "Oferty.net" and urlsplit(u).hostname == "www.oferty.net":
            urls.append(u.replace("https://www.oferty.net/", "https://m.oferty.net/", 1))
        status = 0
        body = ""
        for detail_url in urls:
            status, final_url, html, _ = await self._http_get_retry(detail_url, attempts=2, delays=(0, 0.4))
            if status in {403, 429}:
                return None, "", status
            if status != 200 or len(html) < 100:
                continue
            rec = parse_detail(html, final_url or detail_url, source_name, category_hint=hint)
            body = rec.get("_body") or ""
            rec["category"] = classify_category(rec.get("title") or "", u, body, category_hint=None if source_name == "OLX" else hint)
            if source_name == "OLX" and is_rental_offer(rec.get("title") or "", body, "", u):
                return None, body, status
            if body:
                rec = refine_from_rendered_text(rec, body)
            ok, blocked = self._listing_like(rec, body)
            if blocked:
                return None, body, 403
            if ok and rec.get("canonical_url") and (source_name != "Oferty.net" or rec["canonical_url"] == canonical_url(u, u)):
                return rec, body, status
        return None, body, status

    def source_timeout(self, source):
        return float(source.get("source_timeout_s", self.cfg["browser"].get("source_timeout_s", 300)))

    async def collect_source(self, browser, source):
        """Keep verified partial results when a portal exceeds its total budget."""
        results=[]
        try:
            records, errors, diag = await asyncio.wait_for(
                self._collect_source(browser,source,results),timeout=self.source_timeout(source))
        except asyncio.TimeoutError:
            records=results
            errors=[f"{source['name']}: timeout całego źródła; zachowano {len(results)} rekordów"]
            diag={"source":source["name"],"healthy":False,"fatal":"source timeout",
                  "coverage_complete":False,"detail_timeouts_or_cancelled":1}
        except Exception as exc:
            records=results
            errors=[f"{source['name']}: {type(exc).__name__}: {exc}"]
            diag={"source":source["name"],"healthy":False,"fatal":str(exc),"coverage_complete":False}
        records=list({r["canonical_url"]:r for r in records if r.get("canonical_url")}.values())
        diag.update(records=len(records),errors=len(errors),record_urls=[r["canonical_url"] for r in records])
        diag["with_images"]=sum(bool(r.get("image_url")) for r in records)
        if not records:
            diag["healthy"]=False
            if not errors:
                errors.append(f"{source['name']}: brak zweryfikowanych rekordów")
                diag["errors"]=len(errors)
        return records,errors,diag

    async def _collect_olx_state(self, browser, source, results):
        """Read the actual public, server-rendered listing state, not the
        recommendation grid. Verify page, category, city and radius every time.
        """
        routes=source.get("olx_geo_routes")
        uncovered=source.get("olx_uncovered_areas") or []
        if routes is None:
            center=self.cfg.get("center")
            routes,uncovered=geographic_routes(source.get("olx_geo_anchors",[]),
                                               center)
        pattern=re.compile(source["detail_regex"],re.I)
        max_pages=max(1,int(source.get("state_max_pages",25)))
        max_records=max(1,int(source.get("max_state_records",1000)))
        deadline=time.monotonic()+max(1,self.source_timeout(source)-10)
        statuses=[]; api_statuses=[]; attempts=[]; errors=[]; seen_records=set()
        records_by_id={}; record_urls=set(); parse_failures=[]; all_ids=set()
        blocked=False; capped=False; complete_groups=0
        used_api=False
        max_attempts=max(1,min(3,int(source.get("http_retries",3))))

        async def request(url,json_api=False):
            remaining=deadline-time.monotonic()
            if remaining<=0:
                return None
            try:
                if json_api:
                    return await asyncio.wait_for(self._http_json_get_retry(url,attempts=1),timeout=remaining)
                return await asyncio.wait_for(self._http_get_retry(url,attempts=max_attempts,delays=(0,0.6,1.2)),timeout=remaining)
            except asyncio.TimeoutError:
                return None

        def api_matches(url,route,offset,limit):
            if not isinstance(url,str): return False
            parts=urlsplit(url)
            if parts.scheme!="https" or parts.hostname!="www.olx.pl" or parts.path.rstrip("/")!="/api/v1/offers":
                return False
            params=dict(parse_qsl(parts.query,keep_blank_values=True))
            expected={"category_id":24,"city_id":route["city_id"],"region_id":route["region_id"],
                      "distance":route["distance"],"limit":limit,"offset":offset}
            return all(params.get(k)==str(v) for k,v in expected.items())

        def consume(ads,ids):
            nonlocal capped
            for offer in ads:
                if not isinstance(offer,dict):
                    continue
                identity=ad_identity(offer)
                if identity:
                    ids.add(identity);all_ids.add(identity)
                raw_url=str(offer.get("url") or "")
                url=canonical_url(raw_url,raw_url)
                if not url or not pattern.fullmatch(url):
                    continue
                identity=identity or url
                if identity in seen_records:
                    continue
                if not self._olx_offer_is_plot(offer) or self._olx_offer_is_rental(offer):
                    continue
                if len(results)>=max_records:
                    capped=True
                    break
                # Do not pass profiles, contact/user objects or unrelated
                # seller metadata from OLX's public state into the parser.
                relevant={k:v for k,v in offer.items() if k in {
                    'id','url','title','description','category','map','geo','coordinates','location','price','price_label',
                    'params','createdTime','lastRefreshTime','pushupTime','created_time','last_refresh_time','pushup_time',
                    'photos','status','isActive','city','cityName','region','regionName'}}
                try:
                    record=self._olx_record_from_api(relevant)
                    if record and record.get("canonical_url") and record.get("category") in self.cfg.get("filters",{}).get("categories",["plot"]):
                        seen_records.add(identity)
                        if record["canonical_url"] not in record_urls:
                            record["_olx_listing_id"]=identity
                            record_urls.add(record["canonical_url"])
                            records_by_id[identity]=record
                            results.append(record)
                    else:
                        parse_failures.append(identity)
                except Exception:
                    parse_failures.append(identity)

        async def scan_route(route):
            nonlocal blocked,used_api
            ids=set(); page_numbers=[]; route_errors=[]; page_details=[]
            expected_total=None; expected_pages=None; limit=40; next_api=None
            for n in range(max_pages):
                if capped:
                    route_errors.append("record_limit")
                    break
                url=route["url"] if n==0 else page_url(route["url"],n+1)
                response=await request(url)
                status,final_url,body,hist=response if response else (0,url,"", [0])
                statuses.extend(hist)
                page_detail={"requested_page":n+1,"http_status":status,"url":url,"final_url":final_url}
                page_details.append(page_detail)
                if status in {403,429}:
                    blocked=True;route_errors.append(f"HTTP {status}"); break
                if status==200 and any(marker in body[:2500].lower() for marker in _BLOCK_MARKERS):
                    blocked=True;route_errors.append("access blocked");break
                parsed=read_public_listing(body) if status==200 else None
                listing=None
                if parsed:
                    listing,_=parsed
                    params=listing.get("params") or {}
                    try:
                        valid=(int(listing["pageNumber"])==n and int(listing["categoryId"])==24 and
                               int(params["category_id"])==24 and int(params["city_id"])==int(route["city_id"]) and
                               int(params["region_id"])==int(route["region_id"]) and int(params["distance"])==int(route["distance"]) and
                               int(params.get("offset",-1))==n*int(params.get("limit",40)))
                        if not valid:
                            page_detail["reason"]="page_or_geo_mismatch";listing=None
                    except (TypeError,ValueError,KeyError):
                        page_detail["reason"]="missing_pagination_or_geo";listing=None
                if listing is None:
                    # Only use a next link explicitly published by OLX's
                    # previous verified result page, never after a denial.
                    if n and expected_pages is not None and api_matches(next_api,route,n*limit,limit):
                        response=await request(next_api,True)
                        st,api_final,payload,_text,hist=response if response else (0,next_api,None,"",[0])
                        api_statuses.extend(hist)
                        page_detail["api_status"]=st
                        if st in {403,429}:
                            blocked=True;route_errors.append(f"API HTTP {st}");break
                        if st==200 and api_matches(api_final,route,n*limit,limit) and isinstance(payload,dict) and isinstance(payload.get("data"),list):
                            ads=payload["data"]
                            used_api=True
                            page_detail["transport"]="public-next-json"
                            # A public next link fixes the query and its offset.
                            # Final count/duplicate checks below still apply.
                            next_api=(payload.get("links") or {}).get("next") if isinstance(payload.get("links"),dict) else None
                        else:
                            route_errors.append(f"page {n+1}: HTML/API unavailable");break
                    else:
                        route_errors.append(f"page {n+1}: {page_detail.get('reason') or 'invalid public listing state / HTTP '+str(status)}");break
                else:
                    try:
                        pages=max(1,int(listing["totalPages"]))
                        total=max(0,int(listing["totalElements"]))
                        limit=int(params.get("limit",40))
                        if limit<=0: raise ValueError("invalid limit")
                    except (TypeError,ValueError,KeyError):
                        route_errors.append(f"page {n+1}: missing totals");break
                    if expected_pages is None:
                        expected_pages=pages;expected_total=total
                    elif pages!=expected_pages or total!=expected_total:
                        route_errors.append(f"page {n+1}: result totals changed during scan");break
                    ads=listing["ads"]
                    next_api=(listing.get("links") or {}).get("next")
                    page_detail["transport"]="public-page-state"
                before=len(ids)
                consume(ads,ids)
                page_detail.update(ads=len(ads),new_primary_ids=len(ids)-before)
                page_numbers.append(n+1)
                if capped:
                    route_errors.append("record_limit");break
                if n>0 and len(ids)==before:
                    route_errors.append(f"page {n+1}: repeated IDs");break
                if expected_pages is not None and len(page_numbers)>=expected_pages:
                    if len(ids)<expected_total:
                        route_errors.append(f"primary count shortfall: {len(ids)}/{expected_total}")
                    break
                if n+1>=max_pages:
                    route_errors.append("page_limit")
            done=bool(expected_pages is not None and len(page_numbers)==expected_pages and not route_errors and not blocked)
            detail={"route":route["url"],"city_id":route["city_id"],"distance":route["distance"],
                    "declared_total":expected_total,"declared_pages":expected_pages,
                    "pages_verified":page_numbers,"unique_primary_ids":len(ids),"complete":done,
                    "errors":route_errors,"pages":page_details}
            attempts.append(detail)
            return done,route_errors

        for route in routes:
            if blocked or capped or time.monotonic()>=deadline:
                break
            route_done, route_errors=await scan_route(route)
            # A different verified city with an envelope covering the same
            # fixed circle is a normal search, not an access-control bypass.
            if not route_done and not blocked and not capped:
                for other in route.get("alternatives",[]):
                    if time.monotonic()>=deadline:break
                    route_done, alternate_errors=await scan_route(other)
                    route_errors=route_errors+alternate_errors
                    if route_done or blocked or capped:break
            if route_done:
                complete_groups+=1
            else:
                errors.extend("OLX: "+msg for msg in route_errors)
        geographic_complete=bool(routes and complete_groups==len(routes) and not uncovered and not blocked and not capped)
        if uncovered:
            errors.append("OLX: no verified geographic envelope for fixed area "+", ".join(uncovered))
        if not geographic_complete and not errors:
            errors.append("OLX: geographic scan incomplete")
        if parse_failures:
            errors.append(f"OLX: {len(set(parse_failures))} offer parsing failures")
        # A true geographic scan still cannot prove every listing on the
        # portal is visible, so destructive expiry remains disabled.
        diag={"source":"OLX","collector":"olx-public-page-state-v4","healthy":bool(results and geographic_complete and not errors),
              "coverage_complete":False,"geographic_pages_complete":geographic_complete,
              "geo_routes_completed":complete_groups,"geo_routes_requested":len(routes),
              "geo_attempts":attempts,"http_statuses":statuses,"api_statuses":api_statuses,
              "blocked":int(blocked),"discovered_links":len(all_ids),"detail_pages_ok":len(results),
              "discovery_methods":["olx-public-page-state"]+(["olx-public-next-api"] if used_api else []),
              "state_records":len(results),"parse_failures":len(set(parse_failures)),
              "detail_limit_skipped":int(capped),"detail_timeouts_or_cancelled":0}
        # Legacy fallback is useful if the server changes its state format.
        # It cannot certify geographic coverage and must never turn a partial
        # scan into a healthy one. Do not retry an explicit refusal.
        if not results and not blocked and time.monotonic()<deadline and browser is not None:
            fallback, fallback_errors, fallback_diag=await self._collect_html_source(browser,source,results)
            diag["legacy_fallback"]=fallback_diag
            return fallback,errors+fallback_errors,diag
        return results,errors,diag

    async def _collect_source(self, browser, source, results):
        if source.get("name")=="Otodom":
            return await self._collect_otodom(browser,source,results)
        if source.get("name")=="OLX":
            if source.get("state_first"):
                return await self._collect_olx_state(browser,source,results)
            if not source.get("html_first"):
                return await self._collect_olx(browser,source,results)
            records, errors, diag = await self._collect_html_source(browser,source,results)
            diag["collector"] = "olx-public-html-first"
            denied = diag.get("blocked") or any(status in {403,429} for status in diag.get("http_statuses",[])) or any("blocked" in str(error).lower() for error in errors)
            if records or denied:
                return records, errors, diag
            alternate = {**source, "browser_first":False, "html_supplement":False, "browser_session_fallback":False}
            recovered, api_errors, api_diag = await self._collect_olx(browser, alternate, results)
            api_diag["html_first_diagnostic"] = {key:diag.get(key) for key in ("http_statuses","failed_samples","search_pages_ok","discovered_links")}
            return recovered, api_errors if recovered else errors+api_errors, api_diag
        return await self._collect_html_source(browser,source,results)

    async def _collect_html_source(self, browser, source, results):
        context = await browser.new_context(
            locale="pl-PL",
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/152.0 Safari/537.36"
            ),
            viewport={"width": 1440, "height": 1000},
            extra_http_headers={"Accept-Language": "pl-PL,pl;q=0.9,en;q=0.7"},
        )

        # Heavy assets are irrelevant for scraping and are a major source of navigation
        # stalls on GitHub-hosted runners. Scripts/XHR remain enabled.
        async def _route(route):
            try:
                if route.request.resource_type in {"image", "media", "font"}:
                    await route.abort()
                else:
                    await route.continue_()
            except Exception:
                pass
        try:
            await context.route("**/*", _route)
        except Exception:
            pass

        page = await context.new_page()
        pattern = re.compile(source["detail_regex"], re.I)
        link_hints = {}
        errors = []
        search_pages_ok = 0
        discovery_methods = []
        http_statuses = []

        try:
            max_search_pages = int(source.get("max_search_pages", self.cfg["browser"].get("max_search_pages_per_url", 3)))
            prefer_http = source.get("prefer_http_discovery", True)
            discovery_deadline=time.monotonic()+min(
                float(source.get("discovery_budget_s",120)), self.source_timeout(source)*0.45)
            max_details=int(source.get("max_detail_pages", self.cfg["browser"].get("max_detail_pages_per_source", 120)))

            browser_blocked=False
            for search_url in source["search_urls"]:
                if browser_blocked: break
                if time.monotonic()>=discovery_deadline:
                    errors.append(f"{source['name']}: discovery budget exhausted")
                    break
                if len(link_hints)>=max_details:
                    break
                hint = self._hint_from_search_url(search_url)
                got_for_url = 0
                statuses=[]

                if prefer_http:
                    links_http, statuses = await self._discover_http(search_url, pattern, max_search_pages, source["name"],deadline=min(discovery_deadline,time.monotonic()+25))
                    http_statuses.extend(statuses)
                    if links_http:
                        for h in links_http:
                            link_hints.setdefault(h, hint)
                        got_for_url += len(links_http)
                        search_pages_ok += 1
                        discovery_methods.append("http")

                # Browser is a fallback, not the only discovery path.
                if got_for_url == 0 and not any(status in {403,429} for status in statuses):
                    current = search_url
                    seen_pages = set()
                    seen_for_search=set()
                    for _ in range(max_search_pages):
                        if not current or current in seen_pages or time.monotonic()>=discovery_deadline:
                            break
                        seen_pages.add(current)
                        try:
                            rendered=await asyncio.wait_for(self._goto(page, current, scroll=True),timeout=max(0.1,min(20,discovery_deadline-time.monotonic())))
                            document=BeautifulSoup(rendered,'lxml')
                            heading=clean_text(document.title.get_text(' ',strip=True)) if document.title else ''
                            if any(marker in heading.lower() for marker in _BLOCK_MARKERS):
                                browser_blocked=True
                                errors.append(f"{current}: browser access blocked")
                                break
                            # Do not wait for the whole app. Wait only for links to exist.
                            try:
                                await page.locator("a[href]").first.wait_for(state="attached", timeout=2500)
                            except Exception:
                                pass
                            hrefs = await self._browser_hrefs(page)
                            raw_links,nxt_html=self._extract_links_from_html(page.url or current,rendered,pattern)
                            page_links=list(dict.fromkeys(raw_links+[canonical_url(page.url or current,h) for h in hrefs]))
                            page_links=self._source_filter_discovery(source["name"],rendered,page_links)
                            added = 0
                            new_in_search=set(h for h in page_links if pattern.fullmatch(h))-seen_for_search
                            seen_for_search.update(new_in_search)
                            for h in page_links:
                                if pattern.fullmatch(h):
                                    if h not in link_hints:
                                        added += 1
                                    link_hints.setdefault(h, hint)
                            if any(pattern.fullmatch(h) for h in page_links):
                                search_pages_ok += 1
                            if added:
                                discovery_methods.append("browser")
                            nxt = nxt_html
                            for sel in ['a[rel="next"]', 'a:has-text("Następna")', 'a:has-text("Dalej")']:
                                try:
                                    loc = page.locator(sel).first
                                    if await loc.count():
                                        href = await loc.get_attribute("href")
                                        if href:
                                            nxt = self._navigation_url(current, href)
                                            break
                                except Exception:
                                    pass
                            current = nxt if nxt and urlsplit(nxt).netloc==urlsplit(page.url or search_url).netloc else None
                            if not new_in_search: break
                        except Exception as e:
                            errors.append(f"{current}: {type(e).__name__}: {e}")
                            break

            # Otodom often blocks datacenter search pages. OLX currently exposes many
            # Otodom offers in its results, so use those links only as a *discovery fallback*.
            # Details are still fetched from Otodom itself and normal locality filters apply.
            if not link_hints and source.get("fallback_discovery_urls"):
                for fallback_url in source["fallback_discovery_urls"]:
                    links_http, statuses = await self._discover_http(fallback_url, pattern, 1, source["name"])
                    http_statuses.extend(statuses)
                    for h in links_http:
                        link_hints.setdefault(h, "plot")
                    if links_http:
                        discovery_methods.append("fallback-http")
                        search_pages_ok += 1

            links = list(link_hints.keys())[:max_details]
            detail_ok = 0
            listing_like_count = 0
            blocked_count = 0
            failed_samples = []
            detail_parallel = max(1, int(source.get("parallel_details", self.cfg["browser"].get("parallel_details_per_source", 4))))
            detail_timeout_s=float(source.get("detail_timeout_s", self.cfg["browser"].get("detail_timeout_s", 24)))
            detail_budget_s=float(source.get("detail_budget_s", self.cfg["browser"].get("detail_budget_s", 150)))
            sem = asyncio.Semaphore(detail_parallel)
            counter = 0
            lock = asyncio.Lock()
            prefer_http_details = source.get("prefer_http_details", True)
            detail_methods = {"http": 0, "browser": 0}

            async def one_detail(u):
                nonlocal detail_ok, listing_like_count, counter, blocked_count
                async with sem:
                    rec = None
                    visible = ""
                    status = None
                    try:
                        if prefer_http_details:
                            try:
                                rec, visible, status = await self._parse_http_detail(u, source["name"], link_hints.get(u))
                                if rec is not None:
                                    detail_methods["http"] += 1
                            except Exception as e:
                                async with lock:
                                    errors.append(f"{u}: HTTP detail {type(e).__name__}: {e}")

                        if rec is None and status in {403,429}:
                            blocked_count += 1
                            return
                        if rec is None:
                            p = await context.new_page()
                            try:
                                await self._goto(p, u, reveal_phone=bool(source.get('reveal_phone', True)))
                                try:
                                    await p.locator("h1").first.wait_for(state="visible", timeout=2500)
                                except Exception:
                                    pass
                                try:
                                    html = await p.content()
                                except Exception:
                                    html = ""
                                actual_url=p.url or u
                                rec = parse_detail(html, actual_url, source["name"], category_hint=link_hints.get(u))
                                try:
                                    visible = await p.locator("body").inner_text(timeout=1800)
                                except Exception:
                                    visible = ""
                                try:
                                    h1 = clean_text(await p.locator("h1").first.inner_text(timeout=900))
                                except Exception:
                                    h1 = ""
                                if h1 and (
                                    not rec.get("title")
                                    or len(rec.get("title") or "") < 8
                                    or rec.get("title", " ").lower().startswith(("otodom", "olx", "gratka", "tabelaofert"))
                                ):
                                    rec["title"] = h1[:500]
                                rec["category"] = classify_category(rec.get("title") or "", actual_url, rec.get("_body") or visible, category_hint=None if source["name"]=="OLX" else link_hints.get(u))
                                try:
                                    tel_hrefs = await p.locator('a[href^="tel:"]').evaluate_all("els => els.map(e => e.href)")
                                except Exception:
                                    tel_hrefs = []
                                if not rec.get("phone"):
                                    direct = []
                                    for href in tel_hrefs:
                                        d = re.sub(r"\D", "", str(href))
                                        if len(d) == 11 and d.startswith("48"):
                                            d = d[2:]
                                        if len(d) == 9:
                                            direct.append(f"{d[:3]} {d[3:6]} {d[6:]}")
                                    if direct:
                                        rec["phone"] = direct[0]
                                    else:
                                        cands = phone_candidates(visible)
                                        if cands and cands[0][0] >= 2:
                                            d = cands[0][1]
                                            rec["phone"] = f"{d[:3]} {d[3:6]} {d[6:]}"
                                if visible:
                                    rec = refine_from_rendered_text(rec, rec.get("_body") or visible)
                                detail_methods["browser"] += 1
                            finally:
                                try:
                                    if not p.is_closed():
                                        await p.close()
                                except Exception:
                                    pass

                        listing_like, blocked = self._listing_like(rec or {}, visible)
                        if rec and not pattern.fullmatch(rec.get("canonical_url") or ""):
                            listing_like=False
                            if len(failed_samples)<3:
                                failed_samples.append({"url":u,"title":(rec.get("title") or "")[:160],"blocked":False,"text":"redirect/non-detail URL: "+str(rec.get("canonical_url") or "")[:180]})
                        async with lock:
                            detail_ok += 1
                            if blocked:
                                blocked_count += 1
                            if listing_like:
                                listing_like_count += 1
                            elif len(failed_samples) < 3:
                                failed_samples.append({
                                    "url": u,
                                    "title": ((rec or {}).get("title") or "")[:160],
                                    "blocked": blocked,
                                    "text": (visible or ((rec or {}).get("_body") or ""))[:220].replace("\n", " "),
                                })
                            if listing_like and rec and rec["category"] in self.cfg["filters"]["categories"]:
                                if source["name"] != "OLX" or not is_rental_offer(rec.get("title") or "", rec.get("_body") or visible, "", u):
                                    results.append(rec)
                    except Exception as e:
                        async with lock:
                            errors.append(f"{u}: {type(e).__name__}: {e}")
                    finally:
                        async with lock:
                            counter += 1
                            if counter % 10 == 0 or counter == len(links):
                                print(f"       {source['name']}: szczegóły {counter}/{len(links)}", flush=True)
                    await asyncio.sleep(self.cfg["browser"].get("delay_between_pages_s", 0.15))

            async def bounded_detail(u):
                try:
                    # Batches are at most ``detail_parallel`` wide, so this timeout
                    # measures actual work, not time spent waiting behind 30 other tasks.
                    await asyncio.wait_for(one_detail(u), timeout=detail_timeout_s)
                except asyncio.TimeoutError:
                    async with lock:
                        errors.append(f"{u}: detail timeout after {detail_timeout_s:.0f}s")
                except asyncio.CancelledError:
                    raise

            timed_out_details=0
            started_details=asyncio.get_running_loop().time()
            for i in range(0,len(links),detail_parallel):
                elapsed=asyncio.get_running_loop().time()-started_details
                if elapsed >= detail_budget_s:
                    skipped=len(links)-i
                    timed_out_details += skipped
                    errors.append(f"{source['name']}: detail budget {detail_budget_s:.0f}s exhausted; skipped {skipped} remaining")
                    break
                batch_links=links[i:i+detail_parallel]
                batch=[asyncio.create_task(bounded_detail(u)) for u in batch_links]
                remaining=max(1.0,detail_budget_s-elapsed)
                try:
                    done,pending=await asyncio.wait(batch,timeout=remaining)
                except asyncio.CancelledError:
                    # ``collect_source`` is itself wrapped in a source timeout. Make child
                    # cancellation orderly before the browser context is closed.
                    for t in batch:
                        if not t.done():t.cancel()
                    await asyncio.gather(*batch,return_exceptions=True)
                    raise
                if pending:
                    timed_out_details += len(pending)+max(0,len(links)-i-len(batch))
                    for t in pending: t.cancel()
                    await asyncio.gather(*pending,return_exceptions=True)
                    errors.append(f"{source['name']}: detail budget exhausted inside batch; cancelled {len(pending)}")
                    break

            diagnostics = {
                "source": source["name"],
                "search_pages_ok": search_pages_ok,
                "discovered_links": len(link_hints),
                "discovered_urls": list(link_hints),
                "detail_limit_skipped": len(link_hints)-len(links),
                "coverage_complete": False,
                "detail_pages_ok": listing_like_count,
                "detail_pages_fetched": detail_ok,
                "listing_like": listing_like_count,
                "records": len(results),
                "errors": len(errors),
                "blocked": blocked_count,
                "failed_samples": failed_samples,
                "healthy": bool(search_pages_ok > 0 and links and listing_like_count > 0 and not errors and not blocked_count and listing_like_count==len(links) and len(links)==len(link_hints)),
                "discovery_methods": sorted(set(discovery_methods)),
                "detail_methods": detail_methods,
                "http_statuses": http_statuses[-12:],
                "detail_timeouts_or_cancelled": timed_out_details + sum(1 for e in errors if "detail timeout after" in e),
            }
            return results, errors, diagnostics
        finally:
            try:
                await context.close()
            except Exception:
                pass
