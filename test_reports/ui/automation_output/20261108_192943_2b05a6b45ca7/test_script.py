async def run_test(page, output_dir, page_url):
    import traceback
    try:
        await page.set_viewport_size({"width": 375, "height": 667})
        await page.wait_for_selector('[data-testid="broker-status-pill"]', timeout=15000)
        print('PASS: home loaded')
        assert await page.get_by_text('NEUROTRADE', exact=False).first.is_visible()
        assert await page.locator('[data-testid="market-closed-banner"]').count() == 1
        assert await page.locator('[data-testid="auto-trade-switch"]').count() == 1
        assert await page.locator('[data-testid="manual-call-button"]').count() == 1
        print('PASS: home critical controls visible')
        await page.get_by_text('Sinais', exact=True).click(force=True)
        await page.wait_for_timeout(1200)
        await page.wait_for_selector('[data-testid="filter-chip-todos"]', timeout=10000)
        assert await page.get_by_text('Sinais neurais', exact=True).is_visible()
        assert await page.locator('[data-testid="filter-chip-alta"]').count() == 1
        print('PASS: signals tab loaded')
        await page.get_by_text('IA', exact=True).click(force=True)
        await page.wait_for_timeout(1000)
        await page.wait_for_selector('[data-testid="train-neural-button"]', timeout=10000)
        assert await page.get_by_text('Como funciona', exact=True).is_visible()
        print('PASS: AI tab loaded')
        await page.get_by_text('Ajustes', exact=True).click(force=True)
        await page.wait_for_timeout(1000)
        await page.wait_for_selector('[data-testid="broker-email-input"]', timeout=10000)
        await page.fill('[data-testid="broker-email-input"]','TEST_fake@example.com')
        await page.fill('[data-testid="broker-password-input"]','TEST_bad')
        assert await page.input_value('[data-testid="broker-email-input"]') == 'TEST_fake@example.com'
        print('PASS: settings inputs accept typing')
        await page.screenshot(path='/app/test_reports/ui/automation_output/20261108_192943_2b05a6b45ca7/mobile.jpeg', type="jpeg", quality=40, full_page=False)
    except AssertionError as e:
        print('FINDING: assertion failed', repr(e))
    except Exception as e:
        print('FINDING:', str(e))
        traceback.print_exc()
    error_text = await page.evaluate("""() => { const errorElements = Array.from(document.querySelectorAll('.error, [class*='error'], [id*='error']')); return errorElements.map(el => el.textContent).join(', '); }""")
    print('errors:', error_text or 'none')
