import type { Chat, Message, SpeechContext, Topic } from '../types'
import { normalizeMessagePage } from './threadStore'

const MAX_MESSAGES = 20
/** Messages placed before the names, so that a long history cannot push the names out. */
const MESSAGES_BEFORE_NAMES = 3
const MAX_TEXT_CHARS = 500
const MAX_NAME_CHARS = 80
const MAX_TOTAL_CHARS = 4000

/**
 * What the speech service may need to spell a reply in this thread, nearest first: the last messages, the chat and
 * topic name, who is talking, then earlier messages. The service picks the few rare words itself.
 */
export function speechContext(thread: { chat: Chat; topic?: Topic; messages: Message[] }): SpeechContext {
  const recent = normalizeMessagePage(thread.messages).reverse().filter((message) => !message.service).slice(0, MAX_MESSAGES)
  const spoken = recent.flatMap(messageTexts)
  const names = [thread.topic?.title, thread.chat.title, ...recent.flatMap((message) => [
    message.outgoing ? undefined : message.sender,
    message.replyTo?.sender,
    message.forwardedFrom,
  ])]
  const ranked = [
    ...spoken.slice(0, MESSAGES_BEFORE_NAMES).map((text) => cut(text, MAX_TEXT_CHARS)),
    ...names.map((name) => cut(name, MAX_NAME_CHARS)),
    ...spoken.slice(MESSAGES_BEFORE_NAMES).map((text) => cut(text, MAX_TEXT_CHARS)),
  ]
  const texts: string[] = []
  let total = 0
  for (const text of new Set(ranked)) {
    if (!text) continue
    if (total + text.length > MAX_TOTAL_CHARS) break
    total += text.length
    texts.push(text)
  }
  return { texts }
}

function messageTexts(message: Message): (string | null | undefined)[] {
  const poll = message.poll ? [message.poll.question, ...message.poll.options.map((option) => option.text)].join('\n') : undefined
  return [message.text, poll, message.link?.title].filter(Boolean)
}

function cut(text: string | null | undefined, max: number) {
  const trimmed = text?.trim() ?? ''
  // Never leave the first half of a cut emoji at the end.
  return trimmed.length <= max ? trimmed : trimmed.slice(0, max).replace(/[\ud800-\udbff]$/, '')
}
