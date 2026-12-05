const picker = document.getElementById('file-picker');
const dialog = document.getElementById('upload-dialog');
const dragOverlay = document.getElementById('drag-overlay');
const progress = document.getElementById('upload-progress');
const result = document.getElementById('upload-result');
const bar = document.getElementById('upload-bar');
const stage = document.getElementById('upload-stage');
const filename = document.getElementById('upload-filename');
const percent = document.getElementById('upload-percent');
const transfer = document.getElementById('upload-transfer');
const speed = document.getElementById('upload-speed');
const eta = document.getElementById('upload-eta');
const parts = document.getElementById('upload-parts');
let changed = false;
let uploading = false;
let dragDepth = 0;

document.querySelectorAll('[data-pick-file]').forEach(button => button.addEventListener('click', () => picker.click()));
picker.addEventListener('change', () => uploadFiles(picker.files));

const metadata = document.querySelectorAll('[data-media-meta]');
if (metadata.length) {
    const observer = new IntersectionObserver(entries => {
        entries.filter(entry => entry.isIntersecting).forEach(({ target }) => {
            observer.unobserve(target);
            const media = document.createElement(target.dataset.kind);
            media.preload = 'metadata';
            const release = () => {
                media.removeAttribute('src');
                media.load();
            };
            media.addEventListener('loadedmetadata', () => {
                if (media.videoWidth) {
                    target.textContent = ' · ' + media.videoWidth + ' × ' + media.videoHeight;
                } else if (Number.isFinite(media.duration)) {
                    const seconds = Math.floor(media.duration);
                    target.textContent = ' · ' + Math.floor(seconds / 60) + ':' + String(seconds % 60).padStart(2, '0');
                }
                release();
            }, { once: true });
            media.addEventListener('error', release, { once: true });
            media.src = target.dataset.mediaMeta;
        });
    });
    metadata.forEach(item => observer.observe(item));
}

dialog.addEventListener('cancel', event => { if (uploading) event.preventDefault(); });
dialog.addEventListener('close', () => {
    picker.value = '';
    if (changed && picker.dataset.refresh === '1') location.reload();
});

const includesFiles = event => Array.from(event.dataTransfer?.types || []).includes('Files');

document.addEventListener('dragenter', event => {
    if (!includesFiles(event)) return;
    event.preventDefault();
    if (dialog.open) return;
    dragDepth++;
    dragOverlay.hidden = false;
});
document.addEventListener('dragleave', event => {
    if (!includesFiles(event)) return;
    dragDepth = Math.max(0, dragDepth - 1);
    dragOverlay.hidden = dragDepth === 0;
});
document.addEventListener('dragover', event => {
    if (includesFiles(event)) event.preventDefault();
});
document.addEventListener('drop', event => {
    if (!includesFiles(event)) return;
    event.preventDefault();
    dragDepth = 0;
    dragOverlay.hidden = true;
    uploadFiles(event.dataTransfer.files);
});

const units = ['B', 'KB', 'MB', 'GB'];
function formatSize(bytes) {
    if (bytes < 1024) return Math.max(0, Math.round(bytes)) + ' B';
    const unit = Math.min(units.length - 1, Math.floor(Math.log(bytes) / Math.log(1024)));
    return (bytes / 1024 ** unit).toFixed(1) + ' ' + units[unit];
}

function setProgress(value) {
    bar.value = value;
    percent.textContent = Math.round(value) + '%';
}

async function uploadFiles(selection) {
    if (dialog.open || !selection.length) return;
    const selected = picker.multiple ? Array.from(selection) : [selection[0]];
    const extensions = picker.accept.split(',');
    const files = selected.filter(file => extensions.some(extension => file.name.toLowerCase().endsWith(extension)));
    const skipped = selected.length - files.length;
    const successes = [];
    const failures = [];

    uploading = true;
    progress.hidden = false;
    result.hidden = true;
    dialog.showModal();

    for (const [index, file] of files.entries()) {
        stage.textContent = 'Uploading to MediaNest';
        filename.textContent = files.length > 1 ? (index + 1) + ' of ' + files.length + ' · ' + file.name : file.name;
        setProgress(0);
        transfer.textContent = '0 B / ' + formatSize(file.size);
        speed.textContent = 'Connecting…';
        eta.textContent = '';
        parts.textContent = '';
        try {
            successes.push(await upload(file));
        } catch (error) {
            failures.push(error.message);
        }
    }

    uploading = false;
    changed ||= successes.length > 0;
    progress.hidden = true;
    result.hidden = false;
    const title = document.getElementById('upload-result-title');
    const summary = document.getElementById('upload-result-summary');
    const share = document.getElementById('upload-share');
    const preview = document.getElementById('upload-preview');
    const link = document.getElementById('upload-link');

    title.textContent = successes.length === 1 ? 'File uploaded' : successes.length > 1 ? successes.length + ' files uploaded' : 'Upload unsuccessful';
    const notes = [];
    if (successes.length === 1) notes.push('Your file is ready to share.');
    if (successes.length > 1) notes.push('Open your file library to see the new uploads.');
    if (failures.length) notes.push(failures.length === 1 ? failures[0] : failures.length + ' files could not be uploaded. ' + failures[0]);
    if (skipped) notes.push(skipped === 1 ? 'One file had an unsupported format.' : skipped + ' files had unsupported formats.');
    summary.textContent = notes.join(' ');
    share.hidden = preview.hidden = successes.length !== 1;
    if (successes.length === 1) {
        link.value = new URL('/view/' + encodeURIComponent(successes[0]), location.origin).href;
        preview.href = link.value;
    }
    document.getElementById('upload-done').focus();
}

function upload(file) {
    return new Promise((resolve, reject) => {
        const request = new XMLHttpRequest();
        const form = new FormData();
        const task = crypto.randomUUID?.() || Date.now() + '-' + Math.random().toString(36).slice(2);
        const start = Date.now();
        let settled = false;
        let pollTimer;

        const finish = (callback, value) => {
            settled = true;
            clearTimeout(pollTimer);
            callback(value);
        };

        const poll = async () => {
            try {
                const response = await fetch('/upload-status/' + encodeURIComponent(task));
                if (settled) return;
                const update = await response.json();
                if (settled || ['completed', 'failed'].includes(update.status)) return;
                if (update.status === 'uploading_to_telegram') {
                    stage.textContent = 'Saving your file';
                    setProgress(50 + (update.percent || 0) / 2);
                    transfer.textContent = update.transferred || '';
                    speed.textContent = update.speed || '';
                    eta.textContent = update.eta || '';
                    parts.textContent = update.part_info || '';
                }
            } catch {
                // The upload response remains the source of truth if polling is unavailable.
            }
            if (!settled) pollTimer = setTimeout(poll, 480);
        };

        request.upload.addEventListener('progress', event => {
            if (!event.lengthComputable) return;
            setProgress(50 * event.loaded / event.total);
            transfer.textContent = formatSize(Math.min(file.size, event.loaded)) + ' / ' + formatSize(file.size);
            const rate = event.loaded / Math.max(0.1, (Date.now() - start) / 1000);
            speed.textContent = formatSize(rate) + '/s';
            eta.textContent = rate && event.loaded < event.total ? Math.ceil((event.total - event.loaded) / rate) + 's remaining' : '';
        });
        request.upload.addEventListener('load', () => {
            stage.textContent = 'Processing upload';
            setProgress(50);
            pollTimer = setTimeout(poll, 250);
        });
        request.addEventListener('load', () => {
            const data = request.response;
            if (data?.success && data.file_id) {
                setProgress(100);
                finish(resolve, data.file_id);
            } else {
                const detail = request.status < 500 ? data?.error : '';
                finish(reject, new Error(detail || 'The upload could not be completed. Try again.'));
            }
        });
        request.addEventListener('error', () => finish(reject, new Error('Connection lost during upload. Try again.')));
        request.addEventListener('abort', () => finish(reject, new Error('Upload canceled.')));
        form.append('file', file);
        request.open('POST', picker.dataset.endpoint + '?task_id=' + encodeURIComponent(task));
        request.responseType = 'json';
        request.setRequestHeader('X-CSRFToken', csrfToken);
        request.send(form);
    });
}
