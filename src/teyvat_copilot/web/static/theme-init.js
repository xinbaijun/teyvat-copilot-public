// 在首帧前应用用户手动选的主题，避免闪烁；读写都包 try/catch。
// 单独成文件而不是写在 index.html 里：页面的 CSP 是 script-src 'self'，不允许内联脚本。
try {
  var t = localStorage.getItem('tc.theme')
  if (t === 'light' || t === 'dark') document.documentElement.setAttribute('data-theme', t)
  if (localStorage.getItem('tc.compact') === '1') document.documentElement.setAttribute('data-density', 'compact')
} catch (e) {}
