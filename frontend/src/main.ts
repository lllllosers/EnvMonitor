import { createApp } from 'vue'
import {
  ElButton, ElConfigProvider, ElDialog, ElDropdown, ElDropdownItem, ElDropdownMenu, ElEmpty, ElForm, ElFormItem, ElIcon,
  ElInput, ElOption, ElSelect, ElTable, ElTableColumn, ElTabPane, ElTabs,
} from 'element-plus'
import 'element-plus/dist/index.css'
import App from './App.vue'
import { router } from './router'
import './style.css'

const app = createApp(App)
const components = {
  ElButton, ElConfigProvider, ElDialog, ElDropdown, ElDropdownItem, ElDropdownMenu, ElEmpty, ElForm, ElFormItem, ElIcon,
  ElInput, ElOption, ElSelect, ElTable, ElTableColumn, ElTabPane, ElTabs,
}
for (const [name, component] of Object.entries(components)) app.component(name, component)
app.use(router).mount('#app')
