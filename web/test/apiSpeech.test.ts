import { afterEach, describe, expect, it, vi } from 'vitest'
import { HttpTelegramApi, type TelegramApi } from '../src/api'
import { setDebugSink } from '../src/debugLog'
import { InstrumentedTelegramApi } from '../src/instrumentedApi'
import { REQUEST_AAD_LABEL, decryptWithAad } from '../src/secureAuth'

const SECRET = 'user-secret'
const context = { texts: ['Zephyrine kiosk', 'Priyanka'] }
const wav = () => new Blob(['wav'], { type: 'audio/wav' })

function backend(answer: (url: string) => Response = () => Response.json({ text: 'ok' })) {
  const calls: { url: string; init: RequestInit }[] = []
  vi.stubGlobal('fetch', vi.fn(async (url: string, init: RequestInit) => {
    calls.push({ url, init })
    return answer(url)
  }))
  return calls
}

function api(sttBaseUrl = '') {
  return new HttpTelegramApi('http://backend', () => ({ telegramApiId: '1', telegramApiHash: 'a', backendSharedSecret: SECRET, sttBaseUrl }))
}

describe('speech context and warm-up', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
    setDebugSink(undefined)
  })

  it('seals the context like a request body and keeps it out of the address, headers and logs', async () => {
    const logged: unknown[] = []
    setDebugSink((note, data) => logged.push(note, data))
    const consoleLog = vi.spyOn(console, 'log').mockImplementation((...args) => { logged.push(args) })
    const calls = backend()
    await new InstrumentedTelegramApi(api()).transcribe(wav(), 'en', context)
    const form = calls[0].init.body as FormData
    const sealed = form.get('context') as string
    expect(JSON.parse(await decryptWithAad(sealed, SECRET, REQUEST_AAD_LABEL))).toEqual(context)
    expect(form.get('language')).toBe('en')
    const seen = JSON.stringify([calls[0].url, [...(calls[0].init.headers as Headers)], [...form.keys()], sealed, logged])
    for (const text of context.texts) expect(seen).not.toContain(text)
    consoleLog.mockRestore()
  })

  it('never gives a custom STT server the context or a warm-up', async () => {
    const calls = backend()
    const custom = api('http://stt.example')
    await custom.warmTranscription()
    await custom.transcribe(wav(), 'en', context)
    expect(calls.map((call) => call.url)).toEqual(['http://stt.example/api/transcribe'])
    expect([...(calls[0].init.body as FormData).keys()]).toEqual(['audio', 'language'])
  })

  it('sends no context field when there is none', async () => {
    const calls = backend()
    await api().transcribe(wav(), 'en')
    await api().transcribe(wav(), 'en', { texts: [] })
    for (const call of calls) expect((call.init.body as FormData).has('context')).toBe(false)
  })

  it('asks an old backend to warm up only once, without an error', async () => {
    const calls = backend((url) => url.endsWith('/warm') ? Response.json({ detail: 'Not Found' }, { status: 404 }) : Response.json({ text: 'ok' }))
    const old = api()
    await old.warmTranscription()
    await old.warmTranscription()
    expect(calls).toHaveLength(1)
    expect((await old.transcribe(wav(), 'en', context)).text).toBe('ok')
  })

  it('failing warm-ups never make the rest of the app "Server busy"', async () => {
    const calls = backend((url) => url.endsWith('/warm') ? new Response('', { status: 503, headers: { 'Retry-After': '30' } }) : Response.json([]))
    const phone = api()
    for (let attempt = 0; attempt < 5; attempt += 1) await phone.warmTranscription()
    await expect(phone.listChats()).resolves.toEqual([])
    expect(calls).toHaveLength(6)
  })

  it('the instrumented wrapper passes both on', async () => {
    const inner = { transcribe: vi.fn(async () => ({ text: 'x' })), warmTranscription: vi.fn(async () => undefined) }
    const wrapped = new InstrumentedTelegramApi(inner as unknown as TelegramApi)
    const recording = wav()
    await wrapped.warmTranscription()
    await wrapped.transcribe(recording, 'en', context)
    expect(inner.warmTranscription).toHaveBeenCalledOnce()
    expect(inner.transcribe).toHaveBeenCalledWith(recording, 'en', context)
  })
})
