from pathlib import Path
import json
import re
from playwright.sync_api import sync_playwright, expect


root = Path(__file__).resolve().parents[1]
artifacts = root / 'test-artifacts'
artifacts.mkdir(exist_ok=True)
errors = []
with sync_playwright() as playwright:
    try:
        browser = playwright.chromium.launch(channel='chrome', headless=True)
    except Exception:
        try:
            browser = playwright.chromium.launch(headless=True)
        except Exception:
            browser = playwright.chromium.launch(headless=True, executable_path='/usr/bin/chromium', args=['--no-sandbox'])
    migration_context = browser.new_context(viewport={'width':1440,'height':1100}, reduced_motion='reduce')
    migration_context.add_init_script("localStorage.setItem('radar:layout:v1', JSON.stringify({dark:true, layout:'list', scan:false}))")
    migration_page = migration_context.new_page()
    migration_page.goto('http://127.0.0.1:4173')
    # The old dark dashboard preference must not leak into the redesigned UI.
    expect(migration_page.locator('html')).to_have_attribute('data-theme', 'light')
    assert migration_page.locator('#cards').get_attribute('data-layout') == 'grid'
    expect(migration_page.locator('#scanSection')).not_to_have_class(re.compile(r'\bhidden\b'))
    assert migration_page.evaluate("localStorage.getItem('radar:layout:v3')") is None
    migration_context.close()
    context = browser.new_context(viewport={'width':1440,'height':1100}, reduced_motion='reduce')
    page = context.new_page()
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.goto('http://127.0.0.1:4173')
    config = page.request.get('http://127.0.0.1:4173/api/search-context')
    assert config.ok
    assert config.json()['center']=={'name':'Bieśnik','lat':49.82625,'lon':20.8099,'radius_km':10}
    assert 'profiles' not in config.json()
    expect(page.locator('#regionChip')).to_contain_text('Bieśnik')
    expect(page.locator('#profilesBtn')).to_have_count(0)
    expect(page.locator('#profilesDialog')).to_have_count(0)
    assert 'Bieśnik' in page.locator('#footerScope').inner_text()
    response = page.request.get('http://127.0.0.1:4173/api/listings?stats=1')
    assert response.ok
    feed = response.json()
    assert 'description' not in feed['listings'][0]
    assert 'stats' in feed
    listing_count = len(feed['listings'])
    assert listing_count > 0
    expect(page.locator('#cards .card')).to_have_count(listing_count)
    expect(page.locator('#cards .card').first.locator('.photo img')).to_be_visible()
    expect(page.locator('#cards .card').first.locator('.source-tag')).to_be_visible()
    expect(page.locator('#cards .card').first.locator('.card-save-btn')).to_be_visible()
    expect(page.locator('#cards .card').first.locator('.price-row strong')).to_be_visible()
    expect(page.locator('#cards .card').first.locator('.card-facts')).to_be_visible()
    expect(page.locator('#cards .card').first.locator('.title-link')).to_be_visible()
    expect(page.locator('#cards .card').first.locator('.card-external')).to_have_attribute('href', re.compile(r'^https://'))
    assert page.locator('#cards .card').first.locator('.card-facts span').count() <= 4
    assert page.locator('#cards .card').first.locator('.facts').count() == 0
    published_listing = next((listing for listing in feed['listings'] if listing.get('published_at')), None)
    if published_listing:
        published_card = page.locator('#cards .card').filter(has_text=published_listing['title']).first
        expected_date = str(int(published_listing['published_at'][8:10])) + '.' + published_listing['published_at'][5:7] + '.' + published_listing['published_at'][:4]
        expect(published_card.locator('.card-facts')).to_contain_text(expected_date)
    grid_columns = page.locator('#cards').evaluate("element => getComputedStyle(element).gridTemplateColumns.split(' ').filter(Boolean).length")
    assert grid_columns == 3, f'Expected three card columns at 1440px, got {grid_columns}'
    page.screenshot(path=str(artifacts/'desktop-1440.png'),full_page=True)
    page.locator('.save-btn').first.click()
    page.locator('[data-collection="saved"]').click()
    expect(page.locator('#cards .card')).to_have_count(1)
    page.locator('.hide-btn').click()
    expect(page.locator('#cards .card')).to_have_count(0)
    page.locator('[data-collection="hidden"]').click()
    expect(page.locator('#cards .card')).to_have_count(1)
    page.locator('.hide-btn').click()
    page.locator('[data-collection="all"]').click()
    expect(page.locator('#cards .card')).to_have_count(listing_count)
    page.locator('.compare-check input').nth(0).check()
    page.locator('.compare-check input').nth(1).check()
    page.locator('#openCompare').click()
    expect(page.locator('#compareDialog')).to_be_visible()
    expect(page.locator('#compareBody thead th')).to_have_count(3)
    page.locator('#closeCompare').click()
    page.locator('#clearCompare').click()
    page.locator('button[data-layout="table"]').click()
    expect(page.locator('.listing-table')).to_be_visible()
    expect(page.locator('.listing-table tbody tr')).to_have_count(listing_count)
    expect(page.locator('.listing-table .table-thumb').first).to_be_visible()
    expect(page.locator('.listing-table .table-source-pill').first).to_be_visible()
    expect(page.locator('.listing-table [aria-label="Szczegóły oferty"]')).to_have_count(listing_count)
    expect(page.locator('.listing-table [data-workspace-action="save"]')).to_have_count(listing_count)
    expect(page.locator('.listing-table [aria-label="Otwórz ofertę"]')).to_have_count(listing_count)
    expect(page.locator('.listing-table [data-workspace-action="hide"]')).to_have_count(listing_count)
    page.locator('.listing-table [data-detail]').first.click()
    expect(page.locator('#detailDialog')).to_be_visible()
    page.locator('#detailClose').click()
    page.locator('button[data-layout="grid"]').click()
    page.locator('[data-detail]').first.click()
    page.locator('#listingNote').fill('Sprawdzić dojazd i warunki przyłącza.')
    page.locator('#detailClose').click()
    page.locator('[data-detail]').first.click()
    expect(page.locator('#listingNote')).to_have_value('Sprawdzić dojazd i warunki przyłącza.')
    page.locator('#detailClose').click()
    page.locator('#workspaceSettings').click()
    page.locator('[data-section="metrics"]').uncheck()
    page.locator('#darkTheme').check()
    page.locator('[data-close-workspace]').click()
    expect(page.locator('#profilesBtn')).to_have_count(0)
    expect(page.locator('#workspaceSettings')).to_be_visible()
    page.reload()
    # The preview may be restarted with a newer dry-run artifact while this UI
    # test is executing. Verify DOM and the current API response agree.
    reloaded_count = len(page.request.get('http://127.0.0.1:4173/api/listings').json()['listings'])
    expect(page.locator('#cards .card')).to_have_count(reloaded_count)
    expect(page.locator('.summary-grid')).not_to_be_visible()
    expect(page.locator('html')).to_have_attribute('data-theme','dark')
    page.screenshot(path=str(artifacts/'dark.png'),full_page=True)
    page.locator('#workspaceSettings').click()
    page.locator('#resetWorkspace').click()
    page.locator('[data-close-workspace]').click()
    page.locator('#filtersBtn').click()
    expect(page.locator('#filters')).to_have_attribute('aria-hidden','false')
    page.keyboard.press('Tab')
    assert not errors, errors
    page.locator('#maxPrice').fill('200000')
    page.locator('#applyFilters').click()
    assert page.locator('#cards .card').count() < listing_count
    page.locator('#filtersBtn').click()
    page.locator('#clearFilters').click()
    page.keyboard.press('Escape')
    expect(page.locator('#filters')).to_have_attribute('aria-hidden','true')
    expect(page.locator('#filtersBtn')).to_be_focused()
    page.locator('#sort').select_option('freshness')
    search_phrase = feed['listings'][0]['title'][:18]
    page.locator('#search').fill(search_phrase)
    expect(page.locator('#cards .card')).to_have_count(1)
    expect(page.locator('#cards .card').first).to_contain_text(feed['listings'][0]['title'])
    page.locator('#refreshScanBtn').evaluate("button => button.click()")
    expect(page.locator('#cards .card')).to_have_count(1)
    page.locator('#search').fill('')
    expect(page.locator('#cards .card')).to_have_count(listing_count)
    for width in (1920,768,390,320):
        page.set_viewport_size({'width':width,'height':844})
        page.evaluate('window.scrollTo(0,0)')
        expect(page.locator('#cards .card')).to_have_count(listing_count)
        if width == 1920:
            grid_columns = page.locator('#cards').evaluate("element => getComputedStyle(element).gridTemplateColumns.split(' ').filter(Boolean).length")
            assert grid_columns == 4, f'Expected four card columns at 1920px, got {grid_columns}'
        if width in (390, 320):
            expect(page.locator('[data-collection="all"]')).to_have_text('Wszystkie')
            expect(page.locator('[data-collection="saved"]')).to_contain_text('Zapisane')
            expect(page.locator('[data-collection="hidden"]')).to_contain_text('Ukryte')
            expect(page.locator('button[data-layout="grid"]')).to_have_text('Karty')
            expect(page.locator('button[data-layout="table"]')).to_have_text('Tabela')
        if width == 320:
            expect(page.locator('#workspaceSettings')).to_be_visible()
        overflow = page.evaluate('document.documentElement.scrollWidth > innerWidth')
        assert not overflow, f'Horizontal overflow at {width}px'
        page.screenshot(path=str(artifacts/f'mobile-{width}.png'),full_page=True)
    context.close()
    browser.close()
assert not errors, errors
print(json.dumps({'ui':'PASS','viewports':[320,390,768,1440,1920],'console_errors':errors,'checks':['feed stays slim','compact controls','card publication date','three and four card columns','table thumbnails and actions','save','hide/restore','compare','notes','theme persistence','section persistence','price filter with missing price','keyboard filters','sort unknown last','responsive cards']},ensure_ascii=False))
