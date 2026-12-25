import { createApp } from 'vue'
import 'element-plus/theme-chalk/base.css'
import 'element-plus/theme-chalk/el-overlay.css'
import 'element-plus/theme-chalk/el-dialog.css'
import './style.css'
import './workspace.css'
import './trace.css'
import './dialogs.css'
import './context.css'
import App from './App.vue'

document.documentElement.dataset.theme = localStorage.getItem('cp.theme') || 'light'
createApp(App).mount('#app')
