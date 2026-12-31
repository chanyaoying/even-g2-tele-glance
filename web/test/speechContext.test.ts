import { describe, expect, it } from 'vitest'
import { speechContext } from '../src/controller/speechContext'
import type { Chat, Message } from '../src/types'

const chat: Chat = { id: 1, title: 'Kampong Lantern Club', kind: 'group' }
const message = (id: number, sender: string, text: string, extra: Partial<Message> = {}): Message => ({ id, sender, text, ...extra })

describe('speechContext', () => {
  it('ranks the last messages first, then topic, chat and people, then earlier messages', () => {
    const messages = [
      message(1, 'Oriel', 'first'),
      message(2, 'Priyanka', 'second'),
      message(3, 'Me', 'third', { outgoing: true }),
      message(4, 'Priyanka', 'fourth', { replyTo: { messageId: 1, sender: 'Oriel' }, forwardedFrom: 'Zephyrine News' }),
    ]
    expect(speechContext({ chat, topic: { id: 9, title: 'Kiosk rota' }, messages }).texts).toEqual([
      'fourth', 'third', 'second', 'Kiosk rota', 'Kampong Lantern Club', 'Priyanka', 'Oriel', 'Zephyrine News', 'first',
    ])
  })

  it('orders by message, not by position in the list', () => {
    expect(speechContext({ chat, messages: [message(5, 'A', 'new'), message(4, 'A', 'old')] }).texts.slice(0, 2)).toEqual(['new', 'old'])
  })

  it('leaves out notices, empty texts and repeats, and takes polls and link titles', () => {
    const messages = [
      message(1, 'A', 'A joined the group', { service: true }),
      message(2, 'A', '  '),
      message(3, 'A', 'same'),
      message(4, 'A', 'same', { link: { title: 'Card' } }),
      message(5, 'A', '', { poll: { question: 'Where?', options: [{ text: 'Zephyr Point' }] } }),
    ]
    expect(speechContext({ chat, messages }).texts).toEqual(['Where?\nZephyr Point', 'same', 'Card', 'Kampong Lantern Club', 'A'])
  })

  it('is bounded, keeps the names, and never cuts an emoji in half', () => {
    const messages = Array.from({ length: 60 }, (_, index) => message(index + 1, `Sender ${index}`, `${index} ${'x'.repeat(496)}😀${'y'.repeat(2000)}`))
    const { texts } = speechContext({ chat: { ...chat, title: 'T'.repeat(500) }, messages })
    expect(texts.join('').length).toBeLessThanOrEqual(4000)
    expect(texts).toContain('Sender 59')
    expect(texts).toContain('T'.repeat(80))
    for (const text of texts) expect(text).not.toMatch(/[\ud800-\udbff]$/)
    expect(new TextEncoder().encode(JSON.stringify({ texts })).length).toBeLessThan(32 * 1024)
  })

  it('works for an empty thread', () => {
    expect(speechContext({ chat, messages: [] }).texts).toEqual(['Kampong Lantern Club'])
  })
})
