// Applies the persisted theme (light | dark | system) before React mounts to avoid a flash.
// Kayıtlı temayı (açık | koyu | sistem) React yüklenmeden önce uygular.
;(function () {
  try {
    var pref = localStorage.getItem('finflow.theme') || 'system'
    var dark = pref === 'dark' || (pref === 'system' && window.matchMedia('(prefers-color-scheme: dark)').matches)
    document.documentElement.classList.toggle('dark', dark)
    var lang = localStorage.getItem('finflow.lang')
    if (lang === 'en' || lang === 'tr') document.documentElement.lang = lang
  } catch (e) {
    /* storage unavailable – keep defaults */
  }
})()
