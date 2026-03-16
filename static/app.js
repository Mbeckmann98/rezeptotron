document.addEventListener('DOMContentLoaded', function () {
  const overlay = document.getElementById('loading-overlay');
  const loadingText = document.getElementById('loading-text');

  // ── Mode tabs (URL / Image) ──────────────────────────────────────────────
  const tabs = document.querySelectorAll('.mode-tab');
  const modeUrl = document.getElementById('mode-url');
  const modeImage = document.getElementById('mode-image');

  if (tabs.length) {
    tabs.forEach(function (tab) {
      tab.addEventListener('click', function () {
        tabs.forEach(t => t.classList.remove('active'));
        tab.classList.add('active');
        const mode = tab.dataset.mode;
        modeUrl.classList.toggle('hidden', mode !== 'url');
        modeImage.classList.toggle('hidden', mode !== 'image');
      });
    });
  }

  // ── URL extraction via SSE ───────────────────────────────────────────────
  const extractForm = document.getElementById('extract-form');
  if (extractForm) {
    extractForm.addEventListener('submit', function (e) {
      e.preventDefault();
      const url = document.getElementById('url-input').value.trim();
      if (!url) return;

      showOverlay('Verbindung wird aufgebaut…');

      const yolo = document.getElementById('yolo-checkbox')?.checked;
      const qs = '/extract-stream?url=' + encodeURIComponent(url) + (yolo ? '&yolo=1' : '');
      const evtSource = new EventSource(qs);
      let finished = false;

      evtSource.onmessage = function (event) {
        const data = event.data;
        if (data.startsWith('STATUS:')) {
          setOverlayText(data.slice(7));
        } else if (data.startsWith('DONE:')) {
          finished = true;
          evtSource.close();
          window.location.href = '/preview?token=' + data.slice(5);
        } else if (data.startsWith('YOLO:')) {
          finished = true;
          evtSource.close();
          setOverlayText('Wird direkt in Notion gespeichert…');
          const form = document.createElement('form');
          form.method = 'POST';
          form.action = '/save-yolo';
          const input = document.createElement('input');
          input.type = 'hidden';
          input.name = 'token';
          input.value = data.slice(5);
          form.appendChild(input);
          document.body.appendChild(form);
          form.submit();
        } else if (data.startsWith('ERROR:')) {
          finished = true;
          evtSource.close();
          hideOverlay();
          showError(data.slice(6));
        }
      };

      evtSource.onerror = function () {
        if (finished) return;
        evtSource.close();
        hideOverlay();
        showError('Verbindungsfehler – bitte nochmal versuchen.');
      };
    });
  }

  // ── Image upload ─────────────────────────────────────────────────────────
  const dropZone = document.getElementById('drop-zone');
  const imageInput = document.getElementById('image-input');
  const previewWrap = document.getElementById('image-preview-wrap');
  const previewImg = document.getElementById('image-preview');
  const changeBtn = document.getElementById('image-change-btn');
  const submitBtn = document.getElementById('image-submit-btn');

  if (dropZone) {
    dropZone.addEventListener('click', () => imageInput.click());

    dropZone.addEventListener('dragover', function (e) {
      e.preventDefault();
      dropZone.classList.add('drag-over');
    });
    dropZone.addEventListener('dragleave', () => dropZone.classList.remove('drag-over'));
    dropZone.addEventListener('drop', function (e) {
      e.preventDefault();
      dropZone.classList.remove('drag-over');
      const file = e.dataTransfer.files[0];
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
      const file = imageInput.files[0];
      if (!file) return;

      showOverlay('Bild wird analysiert…');

      const formData = new FormData();
      formData.append('image', file);

      fetch('/upload-image', { method: 'POST', body: formData })
        .then(function (res) { return res.json(); })
        .then(function (data) {
          if (data.error) {
            hideOverlay();
            showError(data.error);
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
    const reader = new FileReader();
    reader.onload = function (e) {
      previewImg.src = e.target.result;
      dropZone.classList.add('hidden');
      previewWrap.classList.remove('hidden');
      // Transfer file to input for FormData
      const dt = new DataTransfer();
      dt.items.add(file);
      imageInput.files = dt.files;
    };
    reader.readAsDataURL(file);
  }

  // ── Preview page: save form ───────────────────────────────────────────────
  const saveForm = document.querySelector('form[action="/save"]');
  if (saveForm) {
    saveForm.addEventListener('submit', function () {
      showOverlay('Wird in Notion gespeichert…');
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
    let box = document.querySelector('.error-box');
    if (!box) {
      box = document.createElement('div');
      box.className = 'error-box';
      const container = document.querySelector('.container');
      const header = container.querySelector('header');
      header.insertAdjacentElement('afterend', box);
    }
    box.textContent = 'Fehler: ' + msg;
    box.scrollIntoView({ behavior: 'smooth' });
  }
});
