(() => {
    const pageCheckbox = document.getElementById('select-file-page');
    const toolbar = document.getElementById('bulk-toolbar');
    const count = document.getElementById('bulk-count');
    const linksDialog = document.getElementById('bulk-links-dialog');
    const deleteDialog = document.getElementById('bulk-delete-dialog');
    const deleteForm = deleteDialog.querySelector('form');
    const cancel = document.getElementById('bulk-delete-cancel');
    const confirm = document.getElementById('bulk-delete-confirm');
    const title = document.getElementById('bulk-delete-title');
    const summary = document.getElementById('bulk-delete-summary');
    const progress = document.getElementById('bulk-delete-progress');
    let pendingRows = [];

    const getCheckboxes = () => Array.from(document.querySelectorAll('[data-select-file]'));
    const selected = () => getCheckboxes().filter(row => row.checked);
    function updateSelection() {
        const checkboxes = getCheckboxes();
        const length = checkboxes.filter(row => row.checked).length;
        pageCheckbox.checked = checkboxes.length > 0 && length === checkboxes.length;
        pageCheckbox.indeterminate = length > 0 && length < checkboxes.length;
        count.textContent = length + ' selected';
        toolbar.hidden = length === 0;
    }
    function selectPage(checked) {
        getCheckboxes().forEach(row => { row.checked = checked; });
        updateSelection();
    }

    pageCheckbox.addEventListener('change', () => selectPage(pageCheckbox.checked));
    document.addEventListener('change', event => {
        if (event.target.matches('[data-select-file]')) updateSelection();
    });
    document.addEventListener('library:changed', updateSelection);
    updateSelection();
    window.addEventListener('pageshow', updateSelection);
    document.getElementById('clear-selection').addEventListener('click', () => {
        selectPage(false);
        pageCheckbox.focus();
    });

    document.getElementById('copy-selected').addEventListener('click', async () => {
        const links = selected().map(row => new URL(row.dataset.shareLink, location.origin).href);
        if (!links.length || await copyText(links.join('\n'))) return;
        const field = document.getElementById('bulk-links');
        field.value = links.join('\n');
        linksDialog.showModal();
        field.focus();
        field.select();
    });

    document.getElementById('delete-selected').addEventListener('click', () => {
        pendingRows = selected().map(checkbox => checkbox.closest('[data-file-row]')).filter(Boolean);
        if (!pendingRows.length) return;
        confirm.disabled = cancel.disabled = false;
        confirm.hidden = false;
        confirm.textContent = 'Delete files';
        cancel.textContent = 'Cancel';
        title.textContent = 'Delete selected files?';
        summary.textContent = pendingRows.length === 1
            ? 'The selected file will be permanently removed.'
            : 'All ' + pendingRows.length + ' selected files will be permanently removed.';
        progress.textContent = '';
        deleteDialog.showModal();
    });

    deleteForm.addEventListener('submit', event => {
        if (event.submitter !== confirm) return;
        event.preventDefault();
        const rowsToDelete = pendingRows.slice();
        pendingRows = [];
        deleteDialog.close();
        if (!rowsToDelete.length) return;

        const fileIds = rowsToDelete.map(row => row.dataset.fileId).filter(Boolean);
        const endpoint = deleteDialog.dataset.bulkDeleteUrl;
        const successLabel = rowsToDelete.length === 1
            ? 'File deleted.'
            : rowsToDelete.length + ' files deleted.';

        window.MediaNestDelete.removeRows(
            rowsToDelete,
            endpoint,
            { file_ids: fileIds },
            {
                success: successLabel,
                error: 'Could not delete the selected files.',
            },
        );
    });
})();
