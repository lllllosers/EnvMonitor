import { createRouter, createWebHistory } from 'vue-router'
import { futureModules } from './navigation'
import { account, restoreAccount } from './api'
import WorkspaceLayout from './components/WorkspaceLayout.vue'
import LoginView from './views/LoginView.vue'
import DashboardView from './views/DashboardView.vue'
import AboutView from './views/AboutView.vue'
import ProjectsView from './views/ProjectsView.vue'
import ProjectDetailView from './views/ProjectDetailView.vue'
import ReceiptView from './views/ReceiptView.vue'
import FutureView from './views/FutureView.vue'
import ProfileView from './views/ProfileView.vue'
import ReferenceView from './views/ReferenceView.vue'
import MethodDetailView from './views/MethodDetailView.vue'
import SampleCatalog from './components/SampleCatalog.vue'
import TaskCatalog from './components/TaskCatalog.vue'
import { catalogs } from './reference'

export const router = createRouter({
  history: createWebHistory(),
  scrollBehavior: (to, from, saved) => saved ?? (to.path === from.path ? false : { top: 0 }),
  routes: [
    { path: '/login', component: LoginView, meta: { title: '登录' } },
    {
      path: '/',
      component: WorkspaceLayout,
      children: [
        { path: '', component: DashboardView, meta: { title: '工作台' } },
        { path: 'projects', component: ProjectsView, meta: { title: '项目管理' } },
        { path: 'projects/:id', component: ProjectDetailView, meta: { title: '项目详情' } },
        { path: 'projects/:id/receive', component: ReceiptView, meta: { title: '接收样品' } },
        { path: 'samples', component: SampleCatalog, meta: { title: '样品总库' } },
        { path: 'tasks', component: TaskCatalog, meta: { title: '检测任务' } },
        { path: 'profile', component: ProfileView, meta: { title: '个人资料' } },
        { path: 'about', component: AboutView, meta: { title: '关于 EnvMonitor' } },
        { path: 'reference', redirect: '/reference/sites' },
        { path: 'methods', redirect: '/reference/methods' },
        { path: 'reference/methods/:id', component: MethodDetailView, meta: { title: '方法详情' } },
        ...catalogs.map(({ key, label }) => ({
          path: 'reference/' + key, component: ReferenceView, props: { catalogKey: key }, meta: { title: label },
        })),
        ...futureModules.map(({ path, title, scope, icon }) => ({
          path: path.slice(1),
          component: FutureView,
          props: { title, scope, icon },
          meta: { title },
        })),
        {
          path: ':pathMatch(.*)*',
          component: FutureView,
          props: { title: '页面不存在', scope: '请从导航选择要打开的页面。' },
          meta: { title: '页面不存在' },
        },
      ],
    },
  ],
})

router.beforeEach(async (to) => {
  if (!account.value) await restoreAccount()
  if (to.path === '/login') return account.value ? '/' : undefined
  if (!account.value) return { path: '/login', query: { next: to.fullPath } }
})

router.afterEach((to) => {
  document.title = `${String(to.meta.title ?? '环境监测实验管理系统')} · EnvMonitor`
})
