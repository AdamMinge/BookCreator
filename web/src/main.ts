import { mount } from 'svelte'
import { get } from 'svelte/store'
import './styles/app.css'
import App from './App.svelte'
import { stripTokenFromUrl } from './lib/api'
import { installCloseHook } from './lib/closePrompt'
import { applyTheme, theme } from './lib/theme'

// The chosen theme before anything is drawn, so that a light choice does not flash dark (dark is the stylesheet's
// default).
applyTheme(get(theme))

// The cookie is set by now; the token must not stay in the address bar or the history.
stripTokenFromUrl()
installCloseHook(window)

const app = mount(App, { target: document.getElementById('app')! })

export default app
