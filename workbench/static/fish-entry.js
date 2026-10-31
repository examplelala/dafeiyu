'use strict';
(() => {
  fetch('/api/fish/state').then(response => response.ok ? response.json() : null)
    .then(data => { if (data?.memory?.name) window.FishName = data.memory.name; }).catch(() => {});
})();
