const csrfToken = document.querySelector('meta[name="csrf-token"]').content;
let toastTimer;

function notifyUser(message) {
    const toast = document.getElementById('toast');
    toast.textContent = message;
    toast.classList.add('visible');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toast.classList.remove('visible'), 2800);
}

async function copyText(value, fallbackInput) {
    try {
        await navigator.clipboard.writeText(value);
        notifyUser('Copied to clipboard.');
        return true;
    } catch {
        if (fallbackInput) {
            fallbackInput.focus();
            fallbackInput.select();
        }
        notifyUser('Clipboard unavailable. Copy the text manually.');
        return false;
    }
}

document.querySelectorAll('[data-menu-button]').forEach(button => {
    const menu = document.getElementById(button.dataset.menuButton);
    const setOpen = open => {
        menu.classList.toggle('is-open', open);
        button.setAttribute('aria-expanded', String(open));
    };
    button.addEventListener('click', () => setOpen(!menu.classList.contains('is-open')));
    menu.querySelectorAll('a').forEach(link => link.addEventListener('click', () => setOpen(false)));
    document.addEventListener('keydown', event => {
        if (event.key === 'Escape' && menu.classList.contains('is-open')) {
            setOpen(false);
            button.focus();
        }
    });
    document.addEventListener('click', event => {
        if (!menu.contains(event.target) && !button.contains(event.target)) setOpen(false);
    });
});

document.querySelectorAll('[data-open-dialog]').forEach(button => {
    button.addEventListener('click', () => document.getElementById(button.dataset.openDialog).showModal());
});

document.querySelectorAll('[data-copy]').forEach(button => {
    const label = button.textContent;
    let feedbackTimer;
    button.addEventListener('click', async () => {
        const field = document.getElementById(button.dataset.copy);
        const copied = await copyText(field.value ?? field.textContent.trim(), field instanceof HTMLInputElement ? field : null);
        if (!copied) return;
        button.textContent = 'Copied';
        clearTimeout(feedbackTimer);
        feedbackTimer = setTimeout(() => { button.textContent = label; }, 1700);
    });
});

function formatStorageSize(sizeBytes) {
    if (!Number.isFinite(sizeBytes) || sizeBytes <= 0) return '0B';
    const units = ['B', 'KB', 'MB', 'GB', 'TB'];
    const index = Math.min(units.length - 1, Math.floor(Math.log(sizeBytes) / Math.log(1024)));
    const scaled = Math.round((sizeBytes / (1024 ** index)) * 100) / 100;
    return `${scaled} ${units[index]}`;
}

window.MediaNestDelete = (() => {
    const library = document.querySelector('[data-file-library]');
    const tableWrap = library?.querySelector('[data-table-wrap]');
    const tbody = tableWrap?.querySelector('tbody');
    const emptyState = library?.querySelector('[data-empty-state]');
    const usedStorageEl = document.querySelector('[data-used-storage]');
    const progressEl = document.querySelector('[data-storage-progress]');
    const totalFilesEl = document.querySelector('[data-total-files]');
    const chipEl = library?.querySelector('[data-library-chip]');
    const paginationEl = library?.querySelector('[data-pagination]');
    const paginationLabelEl = paginationEl?.querySelector('[data-pagination-label]');
    const paginationNextEl = paginationEl?.querySelector('[data-pagination-next]');
    const isFiltered = library?.dataset.filtered === '1';
    const pageSize = Number(library?.dataset.pageSize || 15);
    const currentPage = Number(library?.dataset.currentPage || 1);
    const storageLimit = Number(progressEl?.dataset.limit || 0);

    let totalFiles = Number(library?.dataset.totalFiles || 0);
    let matchingFiles = Number(library?.dataset.matchingFiles || 0);
    let usedBytes = Number(usedStorageEl?.dataset.bytes || 0);
    let pendingDeletes = 0;

    function syncUI(formattedStorage, storagePercentage) {
        if (usedStorageEl) {
            usedStorageEl.dataset.bytes = String(usedBytes);
            usedStorageEl.textContent = formattedStorage || formatStorageSize(usedBytes);
        }
        if (progressEl && storageLimit > 0) {
            const pct = typeof storagePercentage === 'number'
                ? storagePercentage
                : Math.min(100, (usedBytes / storageLimit) * 100);
            progressEl.value = String(pct);
        }
        if (totalFilesEl) {
            totalFilesEl.textContent = String(totalFiles);
        }
        if (chipEl) {
            chipEl.textContent = isFiltered
                ? `${matchingFiles} of ${totalFiles} files`
                : `${totalFiles} ${totalFiles === 1 ? 'file' : 'files'}`;
        }
        const remainingRows = tbody ? tbody.querySelectorAll('[data-file-row]').length : 0;
        const newTotalPages = Math.max(1, Math.ceil(matchingFiles / pageSize));
        if (tableWrap) tableWrap.hidden = remainingRows === 0;
        if (emptyState) emptyState.hidden = remainingRows > 0 || matchingFiles > 0;
        if (paginationEl) {
            paginationEl.hidden = remainingRows === 0 || (newTotalPages <= 1 && currentPage <= 1);
            if (paginationLabelEl) paginationLabelEl.textContent = `Page ${currentPage} of ${newTotalPages}`;
            if (paginationNextEl) paginationNextEl.hidden = currentPage >= newTotalPages;
        }
        document.dispatchEvent(new CustomEvent('library:changed'));
    }

    async function requestDelete(url, body, fallbackError) {
        const options = {
            method: 'POST',
            headers: { 'X-CSRFToken': csrfToken },
        };
        if (body !== undefined) {
            options.headers['Content-Type'] = 'application/json';
            options.body = JSON.stringify(body);
        }
        const response = await fetch(url, options);
        let result = {};
        try { result = await response.json(); } catch {}
        if (response.status === 404) return { missing: true };
        if (!response.ok || !result.success) {
            throw new Error(result.error || fallbackError);
        }
        return result;
    }

    function removeRows(rows, url, body, messages) {
        const targets = rows.filter(row => row && row.isConnected);
        const removedBytes = targets.reduce((sum, row) => sum + (Number(row.dataset.fileSize) || 0), 0);
        const removedCount = targets.length;
        const entries = targets.map(row => {
            const checkbox = row.querySelector('[data-select-file]');
            const wasChecked = Boolean(checkbox && checkbox.checked);
            if (checkbox) checkbox.checked = false;
            const anchor = document.createComment('deleted-row');
            row.replaceWith(anchor);
            return { row, anchor, checkbox, wasChecked };
        });

        pendingDeletes++;
        totalFiles = Math.max(0, totalFiles - removedCount);
        matchingFiles = Math.max(0, matchingFiles - removedCount);
        usedBytes = Math.max(0, usedBytes - removedBytes);
        syncUI();
        if (messages?.success) notifyUser(messages.success);

        (async () => {
            try {
                const result = await requestDelete(url, body, messages?.error || 'Could not delete file.');
                entries.forEach(entry => entry.anchor.remove());
                pendingDeletes--;
                if (pendingDeletes === 0 && result && typeof result.total_files === 'number') {
                    totalFiles = result.total_files;
                    if (!isFiltered) matchingFiles = result.total_files;
                    if (typeof result.used_storage === 'number') usedBytes = result.used_storage;
                    syncUI(result.used_storage_formatted, result.storage_percentage);
                }
                const remainingRows = tbody ? tbody.querySelectorAll('[data-file-row]').length : 0;
                if (pendingDeletes === 0 && tbody && remainingRows === 0 && matchingFiles > 0) {
                    const targetPage = Math.min(currentPage, Math.max(1, Math.ceil(matchingFiles / pageSize)));
                    const nextUrl = new URL(location.href);
                    if (targetPage <= 1) nextUrl.searchParams.delete('page');
                    else nextUrl.searchParams.set('page', String(targetPage));
                    location.replace(nextUrl.toString());
                }
            } catch (error) {
                pendingDeletes--;
                for (let i = entries.length - 1; i >= 0; i--) {
                    const { row, anchor, checkbox, wasChecked } = entries[i];
                    if (checkbox) checkbox.checked = wasChecked;
                    anchor.replaceWith(row);
                }
                totalFiles += removedCount;
                matchingFiles += removedCount;
                usedBytes += removedBytes;
                syncUI();
                notifyUser(error?.message || messages?.error || 'Could not delete this file.');
            }
        })();
    }

    return { removeRows };
})();

const deleteDialog = document.getElementById('delete-dialog');
if (deleteDialog) {
    const form = deleteDialog.querySelector('form');
    const confirm = form.querySelector('[data-confirm-delete]');
    let activeAction = '';
    let activeRow = null;

    document.addEventListener('click', event => {
        const button = event.target.closest('[data-delete-file]');
        if (!button) return;
        activeAction = button.dataset.deleteFile;
        activeRow = button.closest('[data-file-row]');
        form.querySelector('[data-delete-name]').textContent = button.dataset.fileName;
        form.querySelector('[data-delete-error]').textContent = '';
        deleteDialog.showModal();
    });

    form.addEventListener('submit', event => {
        if (event.submitter !== confirm) return;
        event.preventDefault();
        const action = activeAction;
        const row = activeRow;
        activeAction = '';
        activeRow = null;
        deleteDialog.close();
        if (!action) return;

        window.MediaNestDelete.removeRows(row ? [row] : [], action, undefined, {
            success: 'File deleted.',
            error: 'Could not delete this file.',
        });
    });
}
