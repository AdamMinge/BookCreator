import { fireEvent, render, screen, within } from '@testing-library/svelte'
import userEvent from '@testing-library/user-event'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it, vi } from 'vitest'
import type { SelectOption } from '../lib/types'
import LanguageSelect from './LanguageSelect.svelte'
import Select from './Select.svelte'

const FRUIT: SelectOption[] = [
  { value: 'apple', label: 'Apple' },
  { value: 'banana', label: 'Banana' },
  { value: 'cherry', label: 'Cherry' },
  { value: 'blueberry', label: 'Blueberry' },
]

function show(props: Partial<{ value: string; options: SelectOption[]; onchange: (v: string) => void; searchable: boolean; disabled: boolean; placeholder: string }> = {}) {
  render(
    // a label outside the control, the way every field names it
    Select,
    { id: 'fruit', value: 'apple', options: FRUIT, ...props },
  )
  return screen.getByRole('combobox')
}

describe('Select', () => {
  it('opens on click and stays open after the mouse button is released', async () => {
    const trigger = show()
    expect(trigger).toHaveAttribute('aria-expanded', 'false')
    await fireEvent.pointerDown(trigger)
    await fireEvent.pointerUp(trigger)
    await fireEvent.click(trigger)
    expect(trigger).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByRole('listbox')).toBeVisible()
    await fireEvent.pointerUp(screen.getByRole('listbox'))
    expect(trigger).toHaveAttribute('aria-expanded', 'true')
  })

  it('chooses an option on click, closes, and calls onchange once', async () => {
    const onchange = vi.fn()
    const trigger = show({ onchange })
    await userEvent.click(trigger)
    await userEvent.click(screen.getByRole('option', { name: 'Cherry' }))
    expect(onchange).toHaveBeenCalledOnce()
    expect(onchange).toHaveBeenCalledWith('cherry')
    expect(screen.queryByRole('listbox')).toBeNull()
    expect(trigger).toHaveTextContent('Cherry')
    expect(trigger).toHaveFocus()
  })

  it('does not call onchange when the chosen option is the current one', async () => {
    const onchange = vi.fn()
    const trigger = show({ onchange })
    await userEvent.click(trigger)
    await userEvent.click(screen.getByRole('option', { name: 'Apple' }))
    expect(onchange).not.toHaveBeenCalled()
    expect(trigger).toHaveAttribute('aria-expanded', 'false')
  })

  it('keyboard: ArrowDown opens, ArrowDown and Enter choose, Escape closes without change and does not bubble', async () => {
    const onchange = vi.fn()
    const trigger = show({ onchange })
    const heard = vi.fn()
    document.body.addEventListener('keydown', heard)
    try {
      trigger.focus()
      await userEvent.keyboard('{ArrowDown}')
      expect(trigger).toHaveAttribute('aria-expanded', 'true')
      expect(screen.getByRole('option', { name: 'Apple' })).toHaveAttribute('id', trigger.getAttribute('aria-activedescendant'))
      await userEvent.keyboard('{ArrowDown}{Enter}')
      expect(onchange).toHaveBeenCalledWith('banana')
      expect(screen.queryByRole('listbox')).toBeNull()

      heard.mockClear()
      await userEvent.keyboard('{ArrowDown}{ArrowDown}')
      await userEvent.keyboard('{Escape}')
      expect(screen.queryByRole('listbox')).toBeNull()
      expect(onchange).toHaveBeenCalledOnce()
      expect(trigger).toHaveTextContent('Banana')
      expect(heard.mock.calls.some(([e]) => (e as KeyboardEvent).key === 'Escape')).toBe(false)

      // closed again: Escape is not ours, it goes on to a dialog around it
      await userEvent.keyboard('{Escape}')
      expect(heard.mock.calls.some(([e]) => (e as KeyboardEvent).key === 'Escape')).toBe(true)
    } finally {
      document.body.removeEventListener('keydown', heard)
    }
  })

  it('Home and End move to the first and last option, and Tab closes without choosing', async () => {
    const onchange = vi.fn()
    const trigger = show({ onchange, value: 'banana' })
    trigger.focus()
    await userEvent.keyboard('{Enter}{End}')
    expect(screen.getByRole('option', { name: 'Blueberry' })).toHaveAttribute('id', trigger.getAttribute('aria-activedescendant'))
    await userEvent.keyboard('{Home}')
    expect(screen.getByRole('option', { name: 'Apple' })).toHaveAttribute('id', trigger.getAttribute('aria-activedescendant'))
    await userEvent.keyboard('{Tab}')
    expect(screen.queryByRole('listbox')).toBeNull()
    expect(onchange).not.toHaveBeenCalled()
  })

  it('typing a letter jumps to the first matching option', async () => {
    const trigger = show()
    trigger.focus()
    await userEvent.keyboard('{Enter}')
    await userEvent.keyboard('b')
    expect(screen.getByRole('option', { name: 'Banana' })).toHaveAttribute('id', trigger.getAttribute('aria-activedescendant'))
    await userEvent.keyboard('{Enter}')
    expect(trigger).toHaveTextContent('Banana')
  })

  it('typing several letters quickly narrows the jump', async () => {
    const trigger = show()
    trigger.focus()
    await userEvent.keyboard('{Enter}blu')
    expect(screen.getByRole('option', { name: 'Blueberry' })).toHaveAttribute('id', trigger.getAttribute('aria-activedescendant'))
  })

  it('searchable filters by name and shows No match', async () => {
    const trigger = show({ searchable: true })
    await userEvent.click(trigger)
    const search = screen.getByRole('searchbox')
    expect(search).toHaveFocus()
    await userEvent.type(search, 'berr')
    expect(screen.getAllByRole('option').map((o) => o.textContent)).toEqual(['Blueberry'])
    await userEvent.clear(search)
    await userEvent.type(search, 'zzz')
    expect(screen.queryAllByRole('option')).toHaveLength(0)
    expect(screen.getByText('No match')).toBeVisible()
    await userEvent.clear(search)
    await userEvent.type(search, 'an{Enter}')
    expect(trigger).toHaveTextContent('Banana')
    expect(screen.queryByRole('listbox')).toBeNull()
    expect(trigger).toHaveFocus()
  })

  it('click outside closes without change', async () => {
    const onchange = vi.fn()
    const trigger = show({ onchange })
    await userEvent.click(trigger)
    expect(screen.getByRole('listbox')).toBeVisible()
    await userEvent.click(document.body)
    expect(screen.queryByRole('listbox')).toBeNull()
    expect(trigger).toHaveAttribute('aria-expanded', 'false')
    expect(onchange).not.toHaveBeenCalled()
  })

  const rectAt = (top: number, height = 40, left = 20, width = 200) => ({
    x: left, y: top, left, top, right: left + width, bottom: top + height, width, height, toJSON: () => ({}),
  })

  it('does not close on a scroll that comes right after the click (a kinetic touchpad is still scrolling)', async () => {
    const trigger = show()
    await userEvent.click(trigger)
    await fireEvent.scroll(document.body)
    await fireEvent.scroll(document.documentElement)
    await fireEvent.scroll(window)
    expect(trigger).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByRole('listbox')).toBeVisible()
    await fireEvent.scroll(screen.getByRole('listbox')) // its own scrolling too
    expect(trigger).toHaveAttribute('aria-expanded', 'true')
  })

  it('follows its button when something scrolls or the window is resized', async () => {
    const trigger = show()
    const spy = vi.spyOn(trigger, 'getBoundingClientRect').mockReturnValue(rectAt(100))
    await userEvent.click(trigger)
    const popup = screen.getByRole('listbox').closest('.popup') as HTMLElement
    expect(popup.style.top).toBe('144px')
    spy.mockReturnValue(rectAt(60))
    await fireEvent.scroll(document.body)
    expect(trigger).toHaveAttribute('aria-expanded', 'true')
    expect(popup.style.top).toBe('104px')
    spy.mockReturnValue(rectAt(60, 40, 50))
    await fireEvent.resize(window)
    expect(trigger).toHaveAttribute('aria-expanded', 'true')
    expect(popup.style.left).toBe('50px')
  })

  it('closes only when its button has scrolled fully out of the window', async () => {
    const trigger = show()
    const spy = vi.spyOn(trigger, 'getBoundingClientRect').mockReturnValue(rectAt(100))
    await userEvent.click(trigger)
    spy.mockReturnValue(rectAt(-30)) // its bottom edge is still in view (10 px)
    await fireEvent.scroll(document.body)
    expect(trigger).toHaveAttribute('aria-expanded', 'true')
    spy.mockReturnValue(rectAt(-100)) // gone above the window
    await fireEvent.scroll(document.body)
    expect(trigger).toHaveAttribute('aria-expanded', 'false')
    spy.mockReturnValue(rectAt(100))
    await userEvent.click(trigger)
    spy.mockReturnValue(rectAt(window.innerHeight + 10)) // gone below it
    await fireEvent.scroll(document.body)
    expect(trigger).toHaveAttribute('aria-expanded', 'false')
  })

  it('closes when its button has scrolled out of a scrolling parent that clips it', async () => {
    const { container } = render(Select, { id: 'fruit', value: 'apple', options: FRUIT })
    const scroller = document.createElement('div')
    scroller.style.overflow = 'auto'
    container.append(scroller)
    scroller.append(...Array.from(container.children).filter((c) => c !== scroller))
    const trigger = screen.getByRole('combobox')
    vi.spyOn(scroller, 'getBoundingClientRect').mockReturnValue(rectAt(200, 300))
    const spy = vi.spyOn(trigger, 'getBoundingClientRect').mockReturnValue(rectAt(250))
    await userEvent.click(trigger)
    spy.mockReturnValue(rectAt(100)) // above the parent's top edge: clipped, though inside the window
    await fireEvent.scroll(scroller)
    expect(trigger).toHaveAttribute('aria-expanded', 'false')
  })

  it('the clear button of the search box clears it, and a click in the list does not reach a label around the control', async () => {
    const trigger = show({ searchable: true })
    await userEvent.click(trigger)
    const search = screen.getByRole('searchbox')
    await userEvent.type(search, 'ban')
    // the box's own "x" acts in the default handler of its click, so the click must not be prevented
    expect(await fireEvent.click(search)).toBe(true)
    // anywhere else in the list it is (a wrapping <label> would click the button again)
    expect(await fireEvent.click(screen.getByRole('listbox'))).toBe(false)
  })

  it('has no groups API: no caller needs one', () => {
    const source = readFileSync(resolve(process.cwd(), 'src/components/Select.svelte'), 'utf8')
    expect(source).not.toMatch(/groups|SelectGroup/)
  })

  it('has role combobox, aria-controls to a listbox, aria-activedescendant on the highlighted option, aria-selected on the chosen one', async () => {
    const trigger = show({ value: 'banana' })
    expect(trigger.tagName).toBe('BUTTON')
    expect(trigger).toHaveAttribute('id', 'fruit')
    expect(trigger).toHaveAttribute('aria-haspopup', 'listbox')
    await userEvent.click(trigger)
    const list = screen.getByRole('listbox')
    expect(trigger).toHaveAttribute('aria-controls', list.id)
    const chosen = within(list).getByRole('option', { name: 'Banana' })
    expect(chosen).toHaveAttribute('aria-selected', 'true')
    expect(within(list).getByRole('option', { name: 'Apple' })).toHaveAttribute('aria-selected', 'false')
    expect(trigger).toHaveAttribute('aria-activedescendant', chosen.id)
    await userEvent.keyboard('{ArrowDown}')
    expect(trigger).toHaveAttribute('aria-activedescendant', within(list).getByRole('option', { name: 'Cherry' }).id)
    expect(chosen).toHaveAttribute('aria-selected', 'true') // highlighting is not choosing
  })

  it('is named by an external label', () => {
    render(Select, { id: 'fruit', value: 'apple', options: FRUIT })
    const label = document.createElement('label')
    label.htmlFor = 'fruit'
    label.textContent = 'Fruit'
    document.body.prepend(label)
    expect(screen.getByRole('combobox', { name: 'Fruit' })).toBeInTheDocument()
    label.remove()
  })

  it('shows invalid, describedby, and a disabled one does not open', async () => {
    const trigger = show({ disabled: true })
    await userEvent.click(trigger)
    expect(screen.queryByRole('listbox')).toBeNull()
  })

  it('passes invalid and describedby to the button', () => {
    render(Select, { id: 'f2', value: 'apple', options: FRUIT, invalid: true, describedby: 'f2-error' })
    const trigger = screen.getByRole('combobox')
    expect(trigger).toHaveAttribute('aria-invalid', 'true')
    expect(trigger).toHaveAttribute('aria-describedby', 'f2-error')
  })

  it('shows the placeholder when nothing is chosen', async () => {
    const onchange = vi.fn()
    const trigger = show({ value: '', placeholder: 'Pick one', onchange })
    expect(trigger).toHaveTextContent('Pick one')
    await userEvent.click(trigger)
    await userEvent.click(screen.getByRole('option', { name: 'Cherry' }))
    expect(onchange).toHaveBeenCalledWith('cherry')
  })

  it('skips disabled options with the keys, and cannot choose one', async () => {
    const options: SelectOption[] = [
      { value: 'apple', label: 'Apple' },
      { value: 'pear', label: 'Pear', disabled: true },
      { value: 'fig', label: 'Fig' },
    ]
    const onchange = vi.fn()
    const trigger = show({ options, onchange })
    trigger.focus()
    await userEvent.keyboard('{Enter}')
    expect(screen.getByRole('option', { name: 'Pear' })).toHaveAttribute('aria-disabled', 'true')
    await userEvent.keyboard('{ArrowDown}{Enter}') // Apple -> past the disabled Pear -> Fig
    expect(onchange).toHaveBeenCalledWith('fig')
    await userEvent.click(trigger)
    await userEvent.click(screen.getByRole('option', { name: 'Pear' }))
    expect(onchange).toHaveBeenCalledOnce() // a disabled option cannot be chosen
  })

  it('opens above when there is little room below, and stays inside the window', async () => {
    const trigger = show()
    vi.spyOn(trigger, 'getBoundingClientRect').mockReturnValue({
      x: 20, y: 700, left: 20, top: 700, right: 220, bottom: 740, width: 200, height: 40, toJSON: () => ({}),
    })
    await userEvent.click(trigger)
    const list = screen.getByRole('listbox').closest('.popup') as HTMLElement
    expect(list).toHaveAttribute('data-placement', 'above')
    expect(list.style.bottom).not.toBe('')
    expect(list.style.top).toBe('')
    expect(list.style.left).toBe('20px')
    expect(list.style.minWidth).toBe('200px')
  })

  it('opens below when there is room', async () => {
    const trigger = show()
    vi.spyOn(trigger, 'getBoundingClientRect').mockReturnValue({
      x: 20, y: 100, left: 20, top: 100, right: 220, bottom: 140, width: 200, height: 40, toJSON: () => ({}),
    })
    await userEvent.click(trigger)
    const list = screen.getByRole('listbox').closest('.popup') as HTMLElement
    expect(list).toHaveAttribute('data-placement', 'below')
    expect(list.style.top).not.toBe('')
  })

  it('keeps an unlisted value as "<value> (other)"', async () => {
    render(LanguageSelect, { id: 'lang', value: 'xx-YY' })
    const trigger = screen.getByRole('combobox')
    expect(trigger).toHaveTextContent('xx-YY (other)')
    await userEvent.click(trigger)
    expect(screen.getByRole('option', { name: 'xx-YY (other)' })).toHaveAttribute('aria-selected', 'true')
    await userEvent.type(screen.getByRole('searchbox'), 'pol')
    expect(screen.getAllByRole('option').map((o) => o.textContent)).toEqual(['Polski'])
  })

  it('options are at least 2.25rem tall', () => {
    const source = readFileSync(resolve(process.cwd(), 'src/components/Select.svelte'), 'utf8')
    const rule = /\.option\s*\{([^}]*)\}/.exec(source)
    expect(rule, 'an .option rule').not.toBeNull()
    const height = /min-height:\s*([\d.]+)rem/.exec(rule![1])
    expect(height, 'a min-height in rem').not.toBeNull()
    expect(Number(height![1])).toBeGreaterThanOrEqual(2.25)
  })

  it('the list is above dialogs and drawers, and fixed so overflow parents cannot clip it', () => {
    const source = readFileSync(resolve(process.cwd(), 'src/components/Select.svelte'), 'utf8')
    const rule = /\.popup\s*\{([^}]*)\}/.exec(source)
    expect(rule![1]).toMatch(/position:\s*fixed/)
    expect(Number(/z-index:\s*(\d+)/.exec(rule![1])?.[1])).toBeGreaterThan(50)
  })

  it('has no name prop: nothing reads it from a button that never sends input or change', () => {
    const source = readFileSync(resolve(process.cwd(), 'src/components/Select.svelte'), 'utf8')
    expect(source).not.toMatch(/\bname\b\s*[=?:,]/)
    render(LanguageSelect, { id: 'lang', value: 'en' })
    expect(screen.getByRole('combobox')).not.toHaveAttribute('name')
  })

  it('names the list after the control: an outside label names the list too', async () => {
    const label = document.createElement('label')
    label.htmlFor = 'fruit'
    label.textContent = 'Fruit'
    document.body.prepend(label)
    const trigger = show()
    await userEvent.click(trigger)
    expect(screen.getByRole('listbox', { name: 'Fruit' })).toBeInTheDocument()
    label.remove()
  })

  it('names the list by aria-label when there is no label', async () => {
    render(Select, { id: 'x', value: 'apple', options: FRUIT, ariaLabel: 'Pick one' })
    await userEvent.click(screen.getByRole('combobox'))
    expect(screen.getByRole('listbox', { name: 'Pick one' })).toBeInTheDocument()
  })

  it('keeps what is typed in the search box from the form around it', async () => {
    // a form saves on input and change events: the search is not a field of the form
    const seen: string[] = []
    const { container } = render(LanguageSelect, { id: 'lang', value: 'en' })
    const form = document.createElement('form')
    container.parentElement!.append(form)
    form.append(container)
    for (const type of ['input', 'change']) form.addEventListener(type, () => seen.push(type))
    await userEvent.click(screen.getByRole('combobox'))
    await userEvent.type(screen.getByRole('searchbox'), 'pol')
    await userEvent.tab()
    expect(seen).toEqual([])
  })

  it('puts a letter typed on a closed searchable trigger into the search', async () => {
    render(LanguageSelect, { id: 'lang', value: 'en' })
    screen.getByRole('combobox').focus()
    await userEvent.keyboard('p')
    const search = await screen.findByRole('searchbox')
    expect(search).toHaveValue('p')
    expect(search).toHaveFocus()
    await userEvent.keyboard('o')
    expect(search).toHaveValue('po')
    expect(screen.getAllByRole('option').every((o) => /p.*o|po/i.test(o.textContent ?? ''))).toBe(true)
  })
})
