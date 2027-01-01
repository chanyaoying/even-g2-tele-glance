import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { TelegramApi } from '../src/api'
import { EvenHubGlassesBridge } from '../src/bridge/evenBridge'
import { TelegramAppController } from '../src/controller/appController'
import type { AppInput, ScreenModel } from '../src/controller/model'
import type { Chat, Message } from '../src/types'
import { FakeLink } from './fakeLink'

/** The real controller and bridge together on a slow link: whatever is pressed, the glasses end on the app's screen. */
const RUNS = Number(process.env.SCREEN_ORDER_RUNS ?? 150)
const pass = (ms: number) => vi.advanceTimersByTimeAsync(ms)
const chats: Chat[] = [{ id: '1', title: 'Alice', kind: 'user' }, { id: '3', title: 'Ops', kind: 'group' }]

function start(pages: Record<string, Message[]>, answerMs: number) {
  const link = new FakeLink()
  const onGlasses = new Map<number, string>()
  const rebuild = link.rebuildPageContainer
  const text = link.textContainerUpgrade
  link.rebuildPageContainer = async (page: unknown) => {
    const taken = await rebuild(page)
    if (taken) {
      onGlasses.clear()
      for (const part of (page as { textObject?: { containerID: number; content: string }[] }).textObject ?? []) onGlasses.set(part.containerID, part.content)
    }
    return taken
  }
  link.textContainerUpgrade = async (update: unknown) => {
    const taken = await text(update)
    const { containerID, content } = update as { containerID: number; content: string }
    if (taken) onGlasses.set(containerID, content)
    return taken
  }
  const answer = <T>(value: T) => new Promise<T>((resolve) => setTimeout(() => resolve(value), answerMs))
  const api = {
    authStatus: () => answer({ authorized: true }),
    listChats: () => answer(chats),
    listFolders: () => answer([]),
    listTopics: () => answer([]),
    listMessages: (id: string, request?: { beforeId?: unknown; afterId?: unknown }) => answer(request?.beforeId === undefined && request?.afterId === undefined ? pages[String(id)] : []),
    getPhoto: () => answer({ width: 2, height: 1, data: 'AQID' }),
    markRead: () => answer(undefined),
    warmTranscription: () => answer(undefined),
    subscribeUpdates: () => () => undefined,
  } as unknown as TelegramApi
  const bridge = new EvenHubGlassesBridge(link as never)
  const controller = new TelegramAppController(api, bridge as never, 0)
  const wanted = () => (controller as unknown as { model: (state: unknown) => Extract<ScreenModel, { kind: 'sidebar' }> }).model(controller.snapshot)
  return { link, controller, wanted, body: () => onGlasses.get(6) ?? '', stop: () => { controller.dispose(); bridge.dispose(); vi.clearAllTimers() } }
}
const squeezed = (text: string) => text.replace(/\s+/g, '')

beforeEach(() => { vi.useFakeTimers({ now: 1_900_000_000_000 }) })
afterEach(() => { vi.useRealTimers() })

it.each([[false, 150], [true, 150], [true, 1500]])('shows a chat opened while the last picture is still being sent (stuck %s, after %i ms)', async (stuck, pause) => {
  const app = start({ 1: [{ id: '100', sender: 'Ann', text: 'look', media: 'photo' }], 3: [{ id: '200', sender: 'Bob', text: 'hello from ops' }] }, 200)
  const send = app.link.updateImageRawData
  app.link.updateImageRawData = (data) => {
    if (stuck && app.link.pictures.length === 0) app.link.state = 'stuck' // as on real glasses: the first picture gets stuck
    return send(data)
  }
  void app.controller.init()
  await pass(3000)
  void app.controller.dispatch({ type: 'press', index: 0, itemName: 'Alice' })
  for (let n = 0; n < 500 && app.link.pictures.length === 0; n += 1) await pass(10)
  expect(app.link.pictures).toHaveLength(1)
  void app.controller.dispatch({ type: 'doublePress' })
  await pass(pause)
  void app.controller.dispatch({ type: 'press', index: 1, itemName: 'Ops' })
  await pass(300)
  app.link.state = 'healthy'
  await pass(55_000)
  expect(app.body()).toContain('hello from ops')
  app.stop()
})

it('ends on the newest screen, whatever is pressed while a picture is being sent', async () => {
  const wrong: string[] = []
  let compared = 0
  for (let run = 1; run <= RUNS; run += 1) {
    let seed = run
    const random = (below: number) => { seed = (seed * 1103515245 + 12345) & 0x7fffffff; return (seed >> 8) % below }
    const thread = (first: number, name: string) => Array.from({ length: 30 }, (_, index) => ({
      id: String(first + index), sender: name, text: `m${first + index}`, sentAt: '2026-05-29T10:00:00Z', media: random(4) === 0 ? 'photo' : undefined,
    })) as Message[]
    const app = start({ 1: thread(100, 'Ann'), 3: thread(300, 'Bob') }, [0, 40, 200][random(3)])
    void app.controller.init()
    await pass(3000)
    void app.controller.dispatch({ type: 'press', index: 0, itemName: 'Alice' })
    await pass(2000)
    const steps = 4 + random(6)
    for (let step = 0; step < steps; step += 1) {
      const inList = (app.controller.snapshot as { focus?: string }).focus === 'chats'
      const row = random(2)
      const input: AppInput = inList ? { type: 'press', index: row, itemName: chats[row].title }
        : random(6) === 0 ? { type: 'doublePress' } : { type: random(4) ? 'swipeUp' : 'swipeDown' }
      if (random(12) === 0) app.link.state = 'stuck'
      void app.controller.dispatch(input)
      await pass([100, 150, 200, 260, 300, 350, 400][random(7)])
    }
    app.link.state = 'healthy'
    await pass(60_000)
    const want = squeezed(app.wanted().panelBody)
    if (/m[13]\d\d/.test(want)) {
      compared += 1
      if (squeezed(app.body()) !== want) wrong.push(`run ${run}: wanted ${want.slice(0, 60)}, glasses ${squeezed(app.body()).slice(0, 60)}`)
    }
    app.stop()
  }
  expect(compared).toBeGreaterThan(RUNS / 3)
  expect(wrong).toEqual([])
}, 60_000)
