/**
 * Focus what an issue link points at: the element marked `data-focus="<target>"` ("page/page-3",
 * "illustration/ill-2", "dedication"). Returns false if it is not (yet) on screen.
 */
export function focusTarget(target: string | null | undefined, root: ParentNode = document): boolean {
  if (!target) return false
  const el = [...root.querySelectorAll<HTMLElement>('[data-focus]')].find((e) => e.dataset.focus === target)
  if (!el) return false
  el.scrollIntoView?.({ block: 'center' })
  el.focus({ preventScroll: true })
  return true
}
