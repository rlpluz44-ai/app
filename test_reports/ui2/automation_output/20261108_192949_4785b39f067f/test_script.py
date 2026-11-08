async def run_test(page, output_dir, page_url):
    import traceback
    try:
        await page.set_viewport_size({"width":375,"height":667})
        await page.wait_for_selector('[data-testid="broker-status-pill"]', timeout=15000)
        print('PASS home')
        for tid in ['market-closed-banner','auto-trade-switch','manual-call-button']:
            print(tid, await page.locator(f'[data-testid="{tid}"]').count())
        await page.get_by_text('Sinais', exact=True).click(force=True)
        await page.wait_for_timeout(1200)
        print('signals title count', await page.get_by_text('Sinais neurais', exact=True).count())
        print('alta filter count', await page.locator('[data-testid="filter-chip-alta"]').count())
        await page.get_by_text('IA', exact=True).click(force=True)
        await page.wait_for_timeout(1200)
        print('train count', await page.locator('[data-testid="train-neural-button"]').count())
        await page.get_by_text('Ajustes', exact=True).click(force=True)
        await page.wait_for_timeout(1200)
        print('email count', await page.locator('[data-testid="broker-email-input"]').count())
        await page.fill('[data-testid="broker-email-input"]','TEST_fake@example.com')
        print('PASS settings input')
    except Exception as e:
        print('FINDING:', str(e)); traceback.print_exc()
    error_text = await page.evaluate("""() => { const errorElements = Array.from(document.querySelectorAll('.error, [class*="error"], [id*="error"]')); return errorElements.map(el => el.textContent).join(', '); }""")
    print('errors:', error_text or 'none')
