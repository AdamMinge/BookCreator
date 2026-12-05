import { mount } from 'svelte'
import './styles/theme.css'
import App from './App.svelte'
import { stripTokenFromUrl } from './lib/api'
import { installCloseHook } from './lib/closePrompt'

// The cookie is set by now; the token must not stay in the address bar or the history.
stripTokenFromUrl()
installCloseHook(window)

const app = mount(App, { target: document.getElementById('app')! })

export default app
