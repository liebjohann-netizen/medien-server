// Content-Scripts dürfen wegen CORS nicht direkt an MeTube; der Service Worker schon.
chrome.runtime.onMessage.addListener((msg, _sender, reply) => {
  fetch('http://127.0.0.1:8081/add', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    // h264/mp4 1080p: spielt in der Jellyfin-App direkt ohne Umwandeln
    body: JSON.stringify({ url: msg.url, download_type: 'video', format: 'mp4', codec: 'h264', quality: '1080' }),
  })
    .then(r => r.json())
    .then(reply, e => reply({ status: 'error', msg: 'MeTube nicht erreichbar: ' + e }));
  return true; // Antwort kommt async
});
