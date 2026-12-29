from playwright.sync_api import sync_playwright, expect


def run():
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for port, width, expected in [(8921,1280,'20000000'),(8922,390,'6A')]:
            page = browser.new_page(viewport={'width':width,'height':780},is_mobile=width<600,has_touch=width<600)
            errors=[]
            page.on('pageerror',lambda e: errors.append(str(e)))
            page.on('console',lambda m: print(m.text[:100]) if m.type=='error' else None)
            page.set_default_timeout(5000)
            page.goto(f'http://127.0.0.1:{port}')
            assert page.locator('iframe').count()==0
            page.get_by_text('Hỏi trợ lý', exact=True).click()
            chat=page.frame_locator('iframe')
            chat.locator('#choices button').first.click()
            expect(chat.locator('table')).to_contain_text(expected)
            box=page.locator('iframe').bounding_box()
            assert box['width']==(width if width<600 else 410)
            chat.locator('#input').press('Escape')
            page.get_by_text('Báo cáo').click()
            page.get_by_text('Tài khoản').click()
            page.evaluate('Assistant.mount().open()')
            expect(page.locator('iframe')).to_have_count(1)
            expect(chat.locator('table')).to_contain_text(expected)
            page.reload()
            page.get_by_text('Hỏi trợ lý', exact=True).click()
            expect(chat.locator('table')).to_contain_text(expected)
            chat.locator('#input').fill('Tốt nhất?')
            chat.locator('#send').click()
            expect(chat.locator('#log')).to_contain_text('Bạn muốn xem chỉ tiêu nào')
            page.screenshot(path=f'data/assistant/web-{width}.png')
            page.evaluate('Assistant.mount().destroy()')
            expect(page.locator('iframe')).to_have_count(0)
            assert not errors,errors
            print(port,'PASS',box)
            page.close()
        for platform in ('android','ios'):
            page=browser.new_page(viewport={'width':390,'height':780})
            page.set_default_timeout(4000)
            page.add_init_script('''window.calls=[]; const capture=value=>calls.push(typeof value==='string'?JSON.parse(value):value);
              if (location.search==='?android') window.assistant={postMessage:capture};
              else window.webkit={messageHandlers:{assistant:{postMessage:capture}}};''')
            page.goto(f'http://127.0.0.1:8921/widget/v1/index.html?{platform}#native=1')
            assert page.evaluate('calls[0].type')=='ready'
            def emit(kind, payload, idx=-1):
                page.evaluate('''([type,payload,idx])=>assistantReceive({channel:'assistant:1',request_id:calls.at(idx).request_id,type,payload})''',[kind,payload,idx])
            emit('init',{})
            assert page.evaluate('calls.at(-1).type')=='history'
            emit('history',{'context':'first','turns':[{'message':'A','answer':'private'}]})
            page.locator('#input').fill('Doanh thu')
            page.locator('#send').click()
            assert page.evaluate('calls.at(-1).message')=='Doanh thu'
            emit('start',{'context':'second'})
            emit('delta',{'text':'200'})
            emit('done',{})
            expect(page.locator('#log')).not_to_contain_text('private')
            expect(page.locator('#log')).to_contain_text('200')
            page.locator('#input').fill('Tồn kho')
            page.locator('#send').click()
            page.locator('#stop').click()
            assert page.evaluate('calls.at(-1).type')=='cancel'
            emit('delta',{'text':'expired'},-2)
            expect(page.locator('#log')).not_to_contain_text('expired')
            page.locator('#close').click()
            assert page.evaluate('calls.at(-1).type')=='close'
            page.close()
            print(platform, 'browser bridge PASS')
        browser.close()


if __name__=='__main__':
    run()
