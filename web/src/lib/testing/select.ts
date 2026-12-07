import { within } from '@testing-library/svelte'
import userEvent from '@testing-library/user-event'

/** Opens the dropdown whose button this is, and clicks the option named `optionLabel` in its list. */
export async function pick(trigger: HTMLElement, optionLabel: string | RegExp): Promise<void> {
  await userEvent.click(trigger)
  const list = document.getElementById(trigger.getAttribute('aria-controls') ?? '')
  if (!list) throw new Error('The list did not open')
  await userEvent.click(within(list).getByRole('option', { name: optionLabel }))
}

/**
 * Chooses an option of an in-page dropdown the way a person does: opens the one named `labelText`
 * inside `container`, then clicks the option named `optionLabel` in its list.
 */
export async function choose(
  container: HTMLElement,
  labelText: string | RegExp,
  optionLabel: string | RegExp,
): Promise<void> {
  await pick(within(container).getByRole('combobox', { name: labelText }), optionLabel)
}
