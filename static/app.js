document.addEventListener('DOMContentLoaded', function () {
  var overlay = document.getElementById('loading-overlay');
  var loadingText = document.getElementById('loading-text');

  // ── Mode tabs ──────────────────────────────────────────────────────────────
  var tabs = document.querySelectorAll('.mode-tab');
  var modeUrl = document.getElementById('mode-url');
  var modeImage = document.getElementById('mode-image');
  var modeBulk = document.getElementById('mode-bulk');

  if (tabs.length) {
    tabs.forEach(function (tab) {
      tab.addEventListener('click', function () {
        tabs.forEach(function (t) { t.classList.remove('active'); });
        tab.classList.add('active');
        var mode = tab.dataset.mode;
        if (modeUrl) modeUrl.classList.toggle('hidden', mode !== 'url');
        if (modeImage) modeImage.classList.toggle('hidden', mode !== 'image');
        if (modeBulk) modeBulk.classList.toggle('hidden', mode !== 'bulk');
      });
    });
  }

  // ── Cover picker (preview page) ───────────────────────────────────────────
  var coverField = document.getElementById('thumbnail-url');
  if (coverField) {
    var coverImg = document.getElementById('cover-img');
    var coverPreview = document.getElementById('cover-preview');
    var coverEmpty = document.getElementById('cover-empty');
    var coverThumbs = document.getElementById('cover-thumbs');
    var coverMsg = document.getElementById('cover-msg');
    var coverUrlInput = document.getElementById('cover-url-input');
    var coverFile = document.getElementById('cover-file');

    function coverNote(text, isError) {
      coverMsg.textContent = text || '';
      coverMsg.classList.toggle('hidden', !text);
      coverMsg.classList.toggle('is-error', !!isError);
    }

    // `src` is what the browser shows; `value` is what the form submits. They
    // differ for uploads, where the value is a server-side ref.
    function setCover(value, src) {
      coverField.value = value || '';
      var hasCover = !!value;
      coverPreview.classList.toggle('hidden', !hasCover);
      coverEmpty.classList.toggle('hidden', hasCover);
      if (hasCover && src) coverImg.src = src;

      coverThumbs.querySelectorAll('.cover-thumb').forEach(function (btn) {
        btn.classList.toggle('active', btn.dataset.url === value);
      });
    }

    function addThumb(url) {
      if (coverThumbs.querySelector('[data-url="' + CSS.escape(url) + '"]')) return;
      var btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'cover-thumb';
      btn.dataset.url = url;
      btn.title = 'Als Titelbild verwenden';
      var img = document.createElement('img');
      img.src = url;
      img.loading = 'lazy';
      img.alt = '';
      btn.appendChild(img);
      coverThumbs.appendChild(btn);
      coverThumbs.classList.remove('hidden');
    }

    coverThumbs.addEventListener('click', function (e) {
      var btn = e.target.closest('.cover-thumb');
      if (!btn) return;
      setCover(btn.dataset.url, btn.dataset.url);
      coverNote('');
    });

    document.getElementById('cover-url-btn').addEventListener('click', function () {
      var url = coverUrlInput.value.trim();
      if (!url) return;
      coverNote('Bild wird geprüft…');
      fetch('/check-image?url=' + encodeURIComponent(url))
        .then(function (r) { return r.json(); })
        .then(function (d) {
          if (!d.ok) { coverNote(d.error || 'Bild konnte nicht geladen werden.', true); return; }
          addThumb(d.url);
          setCover(d.url, d.url);
          coverUrlInput.value = '';
          coverNote('Bild übernommen (' + d.size_kb + ' KB).');
        })
        .catch(function () { coverNote('Bild konnte nicht geprüft werden.', true); });
    });

    var searchBtn = document.getElementById('cover-search-btn');
    searchBtn.addEventListener('click', function () {
      var title = searchBtn.dataset.title || '';
      searchBtn.disabled = true;
      coverNote('Suche läuft…');
      fetch('/search-images?q=' + encodeURIComponent(title))
        .then(function (r) { return r.json(); })
        .then(function (d) {
          var found = d.images || [];
          found.forEach(addThumb);
          coverNote(found.length
            ? found.length + ' Vorschläge gefunden – zum Auswählen anklicken.'
            : 'Die Bildersuche hat nichts geliefert.', found.length === 0);
        })
        .catch(function () { coverNote('Bildersuche fehlgeschlagen.', true); })
        .finally(function () { searchBtn.disabled = false; });
    });

    document.getElementById('cover-upload-btn').addEventListener('click', function () {
      coverFile.click();
    });

    coverFile.addEventListener('change', function () {
      var file = coverFile.files[0];
      if (!file) return;
      var formData = new FormData();
      formData.append('cover', file);
      coverNote('Foto wird hochgeladen…');
      fetch('/cover-upload', { method: 'POST', body: formData })
        .then(function (r) { return r.json().then(function (d) { return { ok: r.ok, d: d }; }); })
        .then(function (res) {
          if (!res.ok) { coverNote(res.d.error || 'Upload fehlgeschlagen.', true); return; }
          var reader = new FileReader();
          reader.onload = function (e) { setCover(res.d.ref, e.target.result); };
          reader.readAsDataURL(file);
          coverNote('Eigenes Foto übernommen (' + res.d.size_kb + ' KB).');
        })
        .catch(function () { coverNote('Upload fehlgeschlagen.', true); })
        .finally(function () { coverFile.value = ''; });
    });

    document.getElementById('cover-clear-btn').addEventListener('click', function () {
      setCover('', '');
      coverNote('Rezept wird ohne Titelbild gespeichert.');
    });

    // A candidate that 404s between extraction and now should not sit there broken
    coverImg.addEventListener('error', function () {
      if (!coverField.value) return;
      coverNote('Das gewählte Bild lädt nicht mehr – bitte ein anderes wählen.', true);
      setCover('', '');
    });
  }

  // ── Core SSE extraction (reusable) ────────────────────────────────────────
  function runExtraction(url, yolo, callbacks) {
    var qs = '/extract-stream?url=' + encodeURIComponent(url) + (yolo ? '&yolo=1' : '');
    var evtSource = new EventSource(qs);
    var finished = false;

    evtSource.onmessage = function (event) {
      var data = event.data;
      if (data.startsWith('STATUS:')) {
        if (callbacks.onStatus) callbacks.onStatus(data.slice(7));
      } else if (data.startsWith('DONE:')) {
        finished = true;
        evtSource.close();
        if (callbacks.onDone) callbacks.onDone(data.slice(5));
      } else if (data.startsWith('YOLO:')) {
        finished = true;
        evtSource.close();
        if (callbacks.onYolo) callbacks.onYolo(data.slice(5));
      } else if (data.startsWith('ERROR:')) {
        finished = true;
        evtSource.close();
        if (callbacks.onError) callbacks.onError(data.slice(6));
      }
    };

    evtSource.onerror = function () {
      if (finished) return;
      evtSource.close();
      if (callbacks.onError) callbacks.onError('Verbindungsfehler – bitte nochmal versuchen.');
    };
  }

  // ── URL extraction (single mode) ──────────────────────────────────────────
  var extractForm = document.getElementById('extract-form');
  if (extractForm) {
    extractForm.addEventListener('submit', function (e) {
      e.preventDefault();
      var url = document.getElementById('url-input').value.trim();
      if (!url) return;

      showOverlay('Verbindung wird aufgebaut…');
      var yoloBox = document.getElementById('yolo-checkbox');
      var yolo = yoloBox && yoloBox.checked;

      runExtraction(url, yolo, {
        onStatus: setOverlayText,
        onDone: function (token) {
          window.location.href = '/preview?token=' + token;
        },
        onYolo: function (token) {
          setOverlayText('Wird direkt in Notion gespeichert…');
          var form = document.createElement('form');
          form.method = 'POST';
          form.action = '/save-yolo';
          var input = document.createElement('input');
          input.type = 'hidden';
          input.name = 'token';
          input.value = token;
          form.appendChild(input);
          document.body.appendChild(form);
          form.submit();
        },
        onError: function (msg) {
          hideOverlay();
          showError(msg);
        }
      });
    });
  }

  // ── Image upload ──────────────────────────────────────────────────────────
  var dropZone = document.getElementById('drop-zone');
  var imageInput = document.getElementById('image-input');
  var previewWrap = document.getElementById('image-preview-wrap');
  var previewImg = document.getElementById('image-preview');
  var changeBtn = document.getElementById('image-change-btn');
  var submitBtn = document.getElementById('image-submit-btn');

  if (dropZone) {
    dropZone.addEventListener('click', function () { imageInput.click(); });

    dropZone.addEventListener('dragover', function (e) {
      e.preventDefault();
      dropZone.classList.add('drag-over');
    });
    dropZone.addEventListener('dragleave', function () { dropZone.classList.remove('drag-over'); });
    dropZone.addEventListener('drop', function (e) {
      e.preventDefault();
      dropZone.classList.remove('drag-over');
      var file = e.dataTransfer.files[0];
      if (file) loadImagePreview(file);
    });

    imageInput.addEventListener('change', function () {
      if (imageInput.files[0]) loadImagePreview(imageInput.files[0]);
    });

    changeBtn.addEventListener('click', function () {
      previewWrap.classList.add('hidden');
      dropZone.classList.remove('hidden');
      imageInput.value = '';
    });

    submitBtn.addEventListener('click', function () {
      var file = imageInput.files[0];
      if (!file) return;

      showOverlay('Bild wird analysiert…');
      var formData = new FormData();
      formData.append('image', file);

      fetch('/upload-image', { method: 'POST', body: formData })
        .then(function (res) { return res.json(); })
        .then(function (data) {
          if (data.error) {
            hideOverlay();
            showError(data.error);
          } else if (document.getElementById('yolo-checkbox').checked) {
            setOverlayText('Wird direkt in Notion gespeichert…');
            var form = document.createElement('form');
            form.method = 'POST';
            form.action = '/save-yolo';
            var inp = document.createElement('input');
            inp.type = 'hidden';
            inp.name = 'token';
            inp.value = data.token;
            form.appendChild(inp);
            document.body.appendChild(form);
            form.submit();
          } else {
            window.location.href = '/preview?token=' + data.token;
          }
        })
        .catch(function () {
          hideOverlay();
          showError('Fehler beim Hochladen – bitte nochmal versuchen.');
        });
    });
  }

  function loadImagePreview(file) {
    var reader = new FileReader();
    reader.onload = function (e) {
      previewImg.src = e.target.result;
      dropZone.classList.add('hidden');
      previewWrap.classList.remove('hidden');
      var dt = new DataTransfer();
      dt.items.add(file);
      imageInput.files = dt.files;
    };
    reader.readAsDataURL(file);
  }

  // ── Bulk mode ─────────────────────────────────────────────────────────────
  var bulkStartBtn = document.getElementById('bulk-start-btn');
  if (bulkStartBtn) {
    bulkStartBtn.addEventListener('click', startBulk);
  }

  // Check if returning from preview in bulk mode
  var pageParams = new URLSearchParams(window.location.search);
  if (pageParams.get('bulk') === 'continue' && modeBulk) {
    restoreBulkSession();
  }

  function startBulk() {
    var textarea = document.getElementById('bulk-urls');
    var urls = textarea.value.split('\n').map(function (u) { return u.trim(); }).filter(Boolean);
    if (urls.length === 0) return;

    var yolo = document.getElementById('yolo-checkbox').checked;
    sessionStorage.setItem('bulkQueue', JSON.stringify(urls));
    sessionStorage.setItem('bulkAllUrls', JSON.stringify(urls));
    sessionStorage.setItem('bulkTotal', String(urls.length));
    sessionStorage.setItem('bulkYolo', yolo ? '1' : '0');

    renderBulkQueue(urls, 0);
    processBulkNext();
  }

  function restoreBulkSession() {
    var queue = JSON.parse(sessionStorage.getItem('bulkQueue') || '[]');
    var allUrls = JSON.parse(sessionStorage.getItem('bulkAllUrls') || '[]');
    var total = parseInt(sessionStorage.getItem('bulkTotal') || '0');
    if (queue.length === 0 || total === 0) return;

    // Switch to bulk tab
    tabs.forEach(function (t) { t.classList.remove('active'); });
    var bulkTab = document.querySelector('[data-mode="bulk"]');
    if (bulkTab) bulkTab.classList.add('active');
    if (modeUrl) modeUrl.classList.add('hidden');
    if (modeImage) modeImage.classList.add('hidden');
    modeBulk.classList.remove('hidden');

    var doneCount = total - queue.length;
    renderBulkQueue(allUrls, doneCount);
    processBulkNext();
  }

  function renderBulkQueue(allUrls, doneCount) {
    var container = document.getElementById('bulk-queue');
    var list = document.getElementById('bulk-queue-list');
    var progressText = document.getElementById('bulk-progress-text');
    var total = allUrls.length;

    container.classList.remove('hidden');
    progressText.textContent = doneCount + ' / ' + total + ' verarbeitet';

    list.innerHTML = '';
    allUrls.forEach(function (url, i) {
      var isDone = i < doneCount;
      var li = document.createElement('li');
      li.className = 'bulk-item ' + (isDone ? 'done' : 'pending');
      li.dataset.bulkIndex = i;
      var shortUrl = url.length > 65 ? url.slice(0, 62) + '…' : url;
      li.innerHTML =
        '<span class="bulk-item-icon">' + (isDone ? '✅' : '⏸') + '</span>' +
        '<span class="bulk-item-url" title="' + url + '">' + shortUrl + '</span>' +
        '<span class="bulk-item-status">' + (isDone ? 'Gespeichert' : 'Wartend') + '</span>';
      list.appendChild(li);
    });
  }

  function processBulkNext() {
    var queue = JSON.parse(sessionStorage.getItem('bulkQueue') || '[]');
    var total = parseInt(sessionStorage.getItem('bulkTotal') || '0');
    var yolo = sessionStorage.getItem('bulkYolo') === '1';
    var doneCount = total - queue.length;

    if (queue.length === 0) {
      hideOverlay();
      showBulkComplete(total);
      return;
    }

    var url = queue[0];
    var num = doneCount + 1;

    setBulkItemStatus(doneCount, 'processing', '⏳', 'Wird verarbeitet…');
    showOverlay('Rezept ' + num + ' / ' + total + ': Verbindung wird aufgebaut…');

    runExtraction(url, yolo, {
      onStatus: function (msg) {
        setOverlayText('Rezept ' + num + ' / ' + total + ': ' + msg);
      },
      onDone: function (token) {
        hideOverlay();
        // Navigate to preview; bulk session persists in sessionStorage
        window.location.href = '/preview?token=' + token + '&bulk=1';
      },
      onYolo: function (token) {
        setOverlayText('Rezept ' + num + ' / ' + total + ': wird in Notion gespeichert…');
        fetch('/save-yolo', {
          method: 'POST',
          headers: { 'Accept': 'application/json', 'Content-Type': 'application/x-www-form-urlencoded' },
          body: 'token=' + encodeURIComponent(token)
        })
          .then(function (r) { return r.json(); })
          .then(function (data) {
            if (data.error) {
              bulkItemError(doneCount, data.error, total);
            } else {
              bulkItemDone(doneCount, total);
            }
          })
          .catch(function () {
            bulkItemError(doneCount, 'Netzwerkfehler beim Speichern.', total);
          });
      },
      onError: function (msg) {
        bulkItemError(doneCount, msg, total);
      }
    });
  }

  function bulkItemDone(index, total) {
    var queue = JSON.parse(sessionStorage.getItem('bulkQueue') || '[]');
    queue.shift();
    sessionStorage.setItem('bulkQueue', JSON.stringify(queue));
    setBulkItemStatus(index, 'done', '✅', 'Gespeichert');
    updateBulkProgress(total - queue.length, total);
    processBulkNext();
  }

  function bulkItemError(index, msg, total) {
    var queue = JSON.parse(sessionStorage.getItem('bulkQueue') || '[]');
    queue.shift();
    sessionStorage.setItem('bulkQueue', JSON.stringify(queue));
    var shortMsg = msg.length > 55 ? msg.slice(0, 52) + '…' : msg;
    setBulkItemStatus(index, 'error', '❌', shortMsg);
    updateBulkProgress(total - queue.length, total);
    hideOverlay();
    setTimeout(processBulkNext, 1200);
  }

  function setBulkItemStatus(index, state, icon, statusText) {
    var list = document.getElementById('bulk-queue-list');
    if (!list) return;
    var item = list.querySelector('[data-bulk-index="' + index + '"]');
    if (!item) return;
    item.className = 'bulk-item ' + state;
    item.querySelector('.bulk-item-icon').textContent = icon;
    item.querySelector('.bulk-item-status').textContent = statusText;
  }

  function updateBulkProgress(done, total) {
    var el = document.getElementById('bulk-progress-text');
    if (el) el.textContent = done + ' / ' + total + ' verarbeitet';
  }

  function showBulkComplete(total) {
    var el = document.getElementById('bulk-progress-text');
    if (el) el.textContent = '✅ Alle ' + total + ' Rezepte verarbeitet';
    sessionStorage.removeItem('bulkQueue');
    sessionStorage.removeItem('bulkAllUrls');
    sessionStorage.removeItem('bulkTotal');
    sessionStorage.removeItem('bulkYolo');
  }

  // ── Preview page: bulk mode handling ──────────────────────────────────────
  var isBulkPreview = new URLSearchParams(window.location.search).get('bulk') === '1';

  if (isBulkPreview) {
    var bulkQueue = JSON.parse(sessionStorage.getItem('bulkQueue') || '[]');
    var bulkTotal = parseInt(sessionStorage.getItem('bulkTotal') || '0');
    var bulkRemaining = bulkQueue.length;
    var bulkCurrent = bulkTotal - bulkRemaining + 1;

    // Add progress badge to header
    var headerEl = document.querySelector('header');
    if (headerEl) {
      var badge = document.createElement('span');
      badge.className = 'bulk-badge';
      badge.textContent = 'Rezept ' + bulkCurrent + ' / ' + bulkTotal;
      var backLink = headerEl.querySelector('.back-link');
      if (backLink) {
        headerEl.insertBefore(badge, backLink);
      } else {
        headerEl.appendChild(badge);
      }
    }

    // Update save button label
    var previewSubmitBtn = document.querySelector('button[type="submit"]');
    if (previewSubmitBtn) {
      previewSubmitBtn.textContent = bulkRemaining > 1 ? 'Speichern & Weiter →' : 'Speichern & Fertig ✓';
    }
  }

  // ── Preview page: save form ───────────────────────────────────────────────
  var saveForm = document.querySelector('form[action="/save"]');
  if (saveForm) {
    saveForm.addEventListener('submit', function (e) {
      if (isBulkPreview) {
        e.preventDefault();
        showOverlay('Wird in Notion gespeichert…');
        var formData = new FormData(saveForm);
        fetch('/save', {
          method: 'POST',
          headers: { 'Accept': 'application/json' },
          body: formData
        })
          .then(function (r) { return r.json(); })
          .then(function (data) {
            if (data.error) {
              hideOverlay();
              showError(data.error);
            } else {
              var q = JSON.parse(sessionStorage.getItem('bulkQueue') || '[]');
              q.shift();
              sessionStorage.setItem('bulkQueue', JSON.stringify(q));
              window.location.href = '/?bulk=continue';
            }
          })
          .catch(function () {
            hideOverlay();
            showError('Fehler beim Speichern – bitte nochmal versuchen.');
          });
      } else {
        showOverlay('Wird in Notion gespeichert…');
      }
    });
  }

  // ── Helpers ───────────────────────────────────────────────────────────────
  function showOverlay(text) {
    if (overlay) overlay.classList.remove('hidden');
    setOverlayText(text);
  }

  function hideOverlay() {
    if (overlay) overlay.classList.add('hidden');
  }

  function setOverlayText(text) {
    if (loadingText) loadingText.textContent = text;
  }

  function showError(msg) {
    var box = document.querySelector('.error-box');
    if (!box) {
      box = document.createElement('div');
      box.className = 'error-box';
      var container = document.querySelector('.container');
      var anchor = container.querySelector('.hero') || container.querySelector('header');
      if (anchor) {
        anchor.insertAdjacentElement('afterend', box);
      } else {
        container.prepend(box);
      }
    }
    box.textContent = 'Fehler: ' + msg;
    box.scrollIntoView({ behavior: 'smooth' });
  }
});
