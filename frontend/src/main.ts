import { createApp } from 'vue'
import {
  ElButton, ElConfigProvider, ElDialog, ElDropdown, ElDropdownItem, ElDropdownMenu, ElEmpty, ElForm, ElFormItem, ElIcon,
  ElInput, ElOption, ElPagination, ElSelect, ElTable, ElTableColumn, ElTabPane, ElTabs, ElTag,
} from 'element-plus'
import 'element-plus/dist/index.css'
import App from './App.vue'
import { router } from './router'
import './style.css'
import './reference.css'
import './tasks.css'
import './workflow.css'

const viewport = window.visualViewport
function setVisibleHeight() {
  if (viewport?.scale === 1) document.documentElement.style.setProperty('--visible-height', `${viewport.height}px`)
}
viewport?.addEventListener('resize', setVisibleHeight)
setVisibleHeight()

const app = createApp(App)
const components = {
  ElButton, ElConfigProvider, ElDialog, ElDropdown, ElDropdownItem, ElDropdownMenu, ElEmpty, ElForm, ElFormItem, ElIcon,
  ElInput, ElOption, ElPagination, ElSelect, ElTable, ElTableColumn, ElTabPane, ElTabs, ElTag,
}
for (const [name, component] of Object.entries(components)) app.component(name, component)
app.use(router).mount('#app')
