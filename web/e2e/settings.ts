import { tmpdir } from 'node:os'
import { join } from 'node:path'

export const PORT = Number(process.env.BOOKCREATOR_E2E_PORT ?? 5183)
export const TOKEN = 'e2e-token'
/** Everything the end-to-end server keeps (books, presets, preferences) lives here, emptied at every start. */
export const DATA_DIR = join(tmpdir(), 'bookcreator-e2e')
