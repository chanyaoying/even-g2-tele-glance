const wait = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms))

/**
 * The glasses link as it was recorded on real glasses: a page is answered after ~260 ms and a picture after ~680 ms.
 * While the link is stuck a page is refused after 2.1 s and a picture is never answered. `mute` pages get no answer.
 */
export class FakeLink {
  state: 'healthy' | 'stuck' | 'mute' = 'healthy'
  textAnswers: 'yes' | 'no' | 'never' = 'yes'
  shown = ''
  pages: Array<{ text: string; native: boolean; accepted?: boolean }> = []
  pictures: Array<{ first: number; ok: boolean }> = []
  texts: string[] = []
  overlaps: string[] = []
  onPage = false
  startups = 0
  private pageOpen = false
  private pictureOpen = false
  /** Answers held back while the link is stuck. */
  late: Array<() => void> = []

  createStartUpPageContainer = async () => {
    this.startups += 1
    await wait(260)
    this.onPage = true
    return 0
  }
  rebuildPageContainer = (container: unknown) => {
    if (this.pictureOpen) this.overlaps.push('page while a picture is open')
    if (this.pageOpen) this.overlaps.push('page while a page is open')
    const page = { text: JSON.stringify(container), native: JSON.stringify(container).includes('"chat-list') } as FakeLink['pages'][number]
    this.pages.push(page)
    this.pageOpen = true
    return new Promise<boolean>((resolve) => {
      const answer = (accepted: boolean) => {
        this.pageOpen = false
        page.accepted = accepted
        this.onPage = accepted
        if (accepted) this.shown = page.text
        resolve(accepted)
      }
      if (this.state === 'mute') {
        this.late.push(() => answer(true))
        setTimeout(() => { this.pageOpen = false }, 5000)
      } else setTimeout(() => answer(this.state === 'healthy'), this.state === 'healthy' ? 260 : 2100)
    })
  }
  textContainerUpgrade = async (update: unknown) => {
    const content = (update as { content: string }).content
    if (this.pageOpen || !this.onPage) this.overlaps.push('text without its page')
    this.texts.push(content)
    if (this.textAnswers === 'never') return new Promise<boolean>(() => undefined)
    await wait(90)
    if (this.textAnswers === 'no') return false
    this.shown += content
    return true
  }
  updateImageRawData = (data: unknown) => {
    const first = (data as { imageData: Uint8Array }).imageData[0]
    if (this.pageOpen) this.overlaps.push('picture while a page is open')
    if (!this.onPage) this.overlaps.push('picture without its page')
    const picture = { first, ok: false }
    this.pictures.push(picture)
    this.pictureOpen = true
    return new Promise<string>((resolve) => {
      const answer = () => { this.pictureOpen = false; picture.ok = true; resolve('success') }
      if (this.state === 'healthy') setTimeout(answer, 680)
      else {
        this.late.push(answer)
        setTimeout(() => { this.pictureOpen = false }, 8000)
      }
    })
  }
  audioControl = async () => undefined
  onEvenHubEvent = () => undefined
}
