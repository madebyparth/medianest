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

document.querySelectorAll('[data-delete-file]').forEach(button => {
    const dialog = document.getElementById('delete-dialog');
    const form = dialog.querySelector('form');
    const confirm = form.querySelector('[data-confirm-delete]');
    const cancel = form.querySelector('[value="cancel"]');
    button.addEventListener('click', () => {
        form.dataset.action = button.dataset.deleteFile;
        form.querySelector('[data-delete-name]').textContent = button.dataset.fileName;
        form.querySelector('[data-delete-error]').textContent = '';
        dialog.showModal();
    });
    if (form.dataset.bound) return;
    form.dataset.bound = 'true';
    form.addEventListener('submit', async event => {
        if (event.submitter !== confirm) return;
        event.preventDefault();
        if (confirm.disabled) return;
        const errorText = form.querySelector('[data-delete-error]');
        confirm.disabled = true;
        cancel.disabled = true;
        confirm.textContent = 'Deleting…';
        errorText.textContent = '';
        try {
            const response = await fetch(form.dataset.action, { method: 'POST', headers: { 'X-CSRFToken': csrfToken } });
            const result = await response.json();
            if (!response.ok || !result.success) throw new Error(result.error || 'Could not delete this file.');
            location.reload();
        } catch (error) {
            errorText.textContent = error.message || 'Could not delete this file.';
            confirm.disabled = false;
            cancel.disabled = false;
            confirm.textContent = 'Delete file';
        }
    });
    dialog.addEventListener('cancel', event => {
        if (confirm.disabled) event.preventDefault();
    });
});
