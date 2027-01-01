import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { EvenHubGlassesBridge } from '../src/bridge/evenBridge'
import type { ScreenModel } from '../src/controller/model'
import { FakeLink } from './fakeLink'

const wait = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms))
const pass = (ms: number) => vi.advanceTimersByTimeAsync(ms)

const messages = (body: string, extra: Partial<Extract<ScreenModel, { kind: 'sidebar' }>> = {}): Extract<ScreenModel, { kind: 'sidebar' }> => ({
  kind: 'sidebar', title: 'Chat', focus: 'panel', fullWidth: true, sidebarTitle: 'Chats', sidebarItems: [], sidebarSelected: 0,
  panelTitle: '', panelBody: body, panelFooter: 'footer', ...extra,
})
const picture = { panelImage: { chatId: '1', messageId: '9', topLine: 0 } }

describe('a glasses link that gets stuck', () => {
  let link: FakeLink
  let bridge: EvenHubGlassesBridge
  beforeEach(async () => {
    vi.useFakeTimers()
    link = new FakeLink()
    bridge = new EvenHubGlassesBridge(link as never)
    void bridge.render(messages('first'))
    await pass(1000)
    expect(link.shown).toContain('first')
  })
  afterEach(() => {
    bridge.dispose()
    vi.useRealTimers()
  })

  it('redraws by itself once the link works again, however long it was stuck', async () => {
    link.state = 'stuck'
    void bridge.render(messages('second'))
    await pass(120_000)
    expect(link.shown).not.toContain('second')
    link.state = 'healthy'
    await pass(20_000) // hands off: no swipe, no message
    expect(link.shown).toContain('second')
  })

  it('tries less and less often, so a stuck link is not flooded', async () => {
    link.state = 'stuck'
    const before = link.pages.length
    void bridge.render(messages('second'))
    await pass(60_000)
    expect(link.pages.length - before).toBeGreaterThanOrEqual(5)
    expect(link.pages.length - before).toBeLessThanOrEqual(9)
  })

  it('tries again at once when the user does something, with the newest screen', async () => {
    link.state = 'stuck'
    void bridge.render(messages('second'))
    await pass(60_000)
    link.state = 'healthy'
    bridge.enqueueSidebarPanel(messages('third'))
    await pass(3000)
    expect(link.shown).toContain('third')
    expect(link.overlaps).toEqual([])
  })

  it('tries again on any gesture, also one that changes nothing', async () => {
    link.state = 'stuck'
    void bridge.render(messages('second'))
    await pass(50_000)
    while ((link.pages.at(-1)?.accepted) === undefined) await pass(100)
    link.state = 'healthy'
    bridge.nudge()
    await pass(1000)
    expect(link.shown).toContain('second')
  })

  it('recovers a page that is not a chat as well', async () => {
    link.state = 'stuck'
    void bridge.render({ kind: 'text', title: 'Recording', body: 'speak now' })
    await pass(30_000)
    link.state = 'healthy'
    await pass(20_000)
    expect(link.shown).toContain('speak now')
  })

  it('recovers from a page that is never answered', async () => {
    link.state = 'mute'
    void bridge.render(messages('second'))
    await pass(20_000)
    link.state = 'healthy'
    await pass(20_000)
    expect(link.shown).toContain('second')
    expect(link.overlaps).toEqual([])
  })

  it('never sends a picture to a page the glasses refused, and sends it once the page is there', async () => {
    link.state = 'stuck'
    void bridge.render(messages('photo', picture))
    void bridge.pageSettled().then(() => bridge.updateImage(new Uint8Array([7])))
    await pass(40_000)
    expect(link.pictures).toEqual([])
    link.state = 'healthy'
    await pass(20_000)
    expect(link.pictures).toEqual([{ first: 7, ok: true }])
    expect(link.overlaps).toEqual([])
  })

  it('never sends a page while a picture is open, and rests from pictures after one got stuck', async () => {
    void bridge.render(messages('photo', picture))
    await pass(1000)
    link.state = 'stuck'
    void bridge.updateImage(new Uint8Array([7]))
    await pass(500)
    void bridge.render(messages('after'))
    await pass(7000)
    link.state = 'healthy'
    await pass(20_000)
    expect(link.shown).toContain('after')
    expect(link.overlaps).toEqual([])
    void bridge.render(messages('photo 2', picture))
    await pass(1000)
    void bridge.updateImage(new Uint8Array([8]))
    await pass(1000)
    expect(link.pictures.map((p) => p.first)).toEqual([7]) // text only for now
    await pass(60_000)
    expect(link.pictures.map((p) => p.first)).toEqual([7, 8]) // and then the picture that is still wanted
  })

  it('does not bring back the picture of a page that was left', async () => {
    link.state = 'stuck'
    void bridge.render(messages('photo', picture))
    void bridge.pageSettled().then(() => bridge.updateImage(new Uint8Array([7])))
    await pass(10_000)
    void bridge.render(messages('no photo here'))
    link.state = 'healthy'
    await pass(90_000)
    expect(link.shown).toContain('no photo here')
    expect(link.pictures).toEqual([])
  })

  it('holds text back until its page is accepted', async () => {
    void bridge.render(messages('second'))
    await pass(10)
    bridge.enqueueSidebarPanel(messages('third'))
    await pass(200)
    expect(link.texts).toEqual([])
    await pass(1000)
    expect(link.shown).toContain('third')
    expect(link.overlaps).toEqual([])
  })

  it.each(['no', 'never'] as const)('draws the page again when text updates are not taken (%s)', async (answer) => {
    link.textAnswers = answer
    bridge.enqueueSidebarPanel(messages('second'))
    await pass(30_000)
    expect(link.shown).toContain('second')
  })

  it('keeps the glasses-drawn lists after the link was stuck', async () => {
    const list = messages('> Alice', { nativeList: { name: 'chat-list', items: ['Alice'], keys: ['chat:1'] } })
    void bridge.render(list)
    await pass(1000)
    expect(link.pages.at(-1)).toMatchObject({ native: true, accepted: true })
    link.state = 'stuck'
    void bridge.render({ ...list, title: 'Work' })
    await pass(60_000)
    link.state = 'healthy'
    await pass(20_000)
    expect(bridge.supportsNativeList()).toBe(true)
    expect(link.pages.at(-1)).toMatchObject({ native: true, accepted: true })
  })

  it('says when the glasses stop answering and when they are back', async () => {
    const said: boolean[] = []
    bridge.onLinkChange((ok) => said.push(ok))
    link.state = 'stuck'
    void bridge.render(messages('second'))
    await pass(2500)
    expect(said).toEqual([]) // one refusal is common and recovers
    await pass(20_000)
    expect(said).toEqual([false])
    link.state = 'healthy'
    await pass(20_000)
    expect(said).toEqual([false, true])
  })

  it('stops trying when the app closes the bridge', async () => {
    link.state = 'stuck'
    void bridge.render(messages('second'))
    await pass(5000)
    bridge.dispose()
    await pass(3000)
    const before = link.pages.length
    await pass(60_000)
    expect(link.pages.length).toBe(before)
    expect(vi.getTimerCount()).toBe(0)
  })
})

describe('a glasses link that is stuck when the app starts', () => {
  it.each(['refuses', 'throws'] as const)('gets the chat list on the glasses later (%s)', async (how) => {
    vi.useFakeTimers()
    const link = new FakeLink()
    const start = link.createStartUpPageContainer
    let bad = true
    link.createStartUpPageContainer = async () => {
      if (!bad) return start()
      await wait(2100)
      if (how === 'throws') throw new Error('gone')
      return 1
    }
    link.state = 'stuck'
    const bridge = new EvenHubGlassesBridge(link as never)
    void bridge.render(messages('first'))
    await pass(30_000)
    bad = false
    link.state = 'healthy'
    await pass(40_000)
    expect(link.shown).toContain('first')
    bridge.dispose()
    vi.useRealTimers()
  })
})

describe('found by review on 2 Jan 2027', () => {
  it('the picture comes back after a redraw for failed texts', async () => {
    vi.useFakeTimers(); const link=new FakeLink(); const b=new EvenHubGlassesBridge(link as never)
    void b.render(messages('first')); await pass(1000)
    void b.render(messages('photo',picture)); await pass(1000)
    void b.updateImage(new Uint8Array([7])); await pass(2000)
    expect(link.pictures).toEqual([{first:7,ok:true}])
    const pages=link.pages.length
    link.textAnswers='no'; b.enqueueSidebarPanel(messages('photo',{...picture,panelFooter:'Ann is typing'})); await pass(600); link.textAnswers='yes'
    await pass(120000)
    expect(link.pages.length).toBeGreaterThan(pages)
    expect(link.pictures.length).toBe(2)
    b.dispose(); vi.useRealTimers()
  })
  it('starts the first page again after a refused start, also when the host refuses everything else', async () => {
    vi.useFakeTimers(); const link=new FakeLink(); const start=link.createStartUpPageContainer; const reb=link.rebuildPageContainer
    let calls=0, has=false
    link.createStartUpPageContainer=async()=>{ calls++; if(calls===1){await wait(2100);return 1}; const r=await start(); has=true; return r }
    link.rebuildPageContainer=(c:unknown)=>{ if(has) return reb(c); link.pages.push({text:'',native:false,accepted:false}); return wait(100).then(()=>false) }
    const b=new EvenHubGlassesBridge(link as never); void b.render(messages('first'))
    await pass(600000)
    expect(link.shown).toContain('first')
    b.dispose(); vi.useRealTimers()
  })
  it('takes a late yes for an answer instead of sending the same page for ever', async () => {
    vi.useFakeTimers(); const link=new FakeLink(); const b=new EvenHubGlassesBridge(link as never)
    void b.render(messages('first')); await pass(1000)
    link.rebuildPageContainer=(c:unknown)=>{link.pages.push({text:JSON.stringify(c),native:false}); return wait(6500).then(()=>true)}
    const n=link.pages.length; void b.render(messages('second')); await pass(600000)
    expect(link.pages.length - n).toBeLessThanOrEqual(2)
    b.dispose(); vi.useRealTimers()
  })
})
