// Shows alerts from the PC while the app is closed (jarvis_alerts.py). It keeps nothing and never touches the app's own traffic.
self.addEventListener('install', () => self.skipWaiting())
self.addEventListener('activate', e => e.waitUntil(self.clients.claim()))
self.addEventListener('push', e => {
  let got = {}
  try { got = e.data.json() } catch {}
  e.waitUntil(self.registration.showNotification(got.title || 'Jarvis', {body: got.words || '', icon: '/icon-192.png', data: {page: ['today', 'talk', 'skills'].includes(got.page) ? got.page : 'robot'}}))
})
self.addEventListener('notificationclick', e => {
  e.notification.close()
  const page = e.notification.data?.page || 'today'
  e.waitUntil((async () => {
    const [open] = await self.clients.matchAll({type: 'window', includeUncontrolled: true})
    if (!open) return self.clients.openWindow('/#' + page)
    open.postMessage({page})
    return open.focus()
  })())
})
