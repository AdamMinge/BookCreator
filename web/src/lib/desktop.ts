// What only the desktop shell can do. In a plain browser (and in tests) none of it exists.

interface DesktopWindow {
  pywebview?: { api?: { choose_folder?: (start?: string | null) => Promise<string | null> } }
}

const shell = () => (window as unknown as DesktopWindow).pywebview?.api

/** True when the native folder picker is there (it appears once pywebview has finished loading). */
export function canChooseFolder(): boolean {
  return typeof shell()?.choose_folder === 'function'
}

/** The folder the user picked, or null if they cancelled or there is no picker. */
export async function chooseFolder(start?: string | null): Promise<string | null> {
  const choose = shell()?.choose_folder
  if (typeof choose !== 'function') return null
  try {
    return (await choose(start || null)) || null
  } catch {
    return null // the text box is still there
  }
}
