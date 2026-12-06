// Filter state follows the browser history entry. No drafts, passwords or data are persisted.
export function readListHistory<T>(key: string, defaults: T): T {
  return { ...defaults, ...window.history.state?.envmonitorLists?.[key] }
}

export function writeListHistory(key: string, state: object) {
  const history = window.history
  history.replaceState({
    ...history.state,
    envmonitorLists: { ...history.state?.envmonitorLists, [key]: state },
  }, '')
}
