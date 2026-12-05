const apiKey = document.getElementById('api-key');
const showKey = document.getElementById('show-key');
const toggleVisibility = visible => {
    apiKey.type = visible ? 'text' : 'password';
    showKey.textContent = visible ? 'Hide' : 'Show';
    showKey.setAttribute('aria-pressed', String(visible));
};

showKey.addEventListener('click', () => toggleVisibility(apiKey.type === 'password'));
document.getElementById('copy-key').addEventListener('click', () => {
    if (apiKey.value) copyText(apiKey.value, apiKey);
});
const regenerate = document.getElementById('regenerate-key');
const regenerateDialog = document.getElementById('regenerate-dialog');
const cancelRegenerate = regenerateDialog.querySelector('[value="cancel"]');
regenerateDialog.addEventListener('cancel', event => {
    if (regenerate.disabled) event.preventDefault();
});
regenerate.addEventListener('click', async () => {
    const errorText = document.getElementById('regenerate-error');
    errorText.textContent = '';
    regenerate.disabled = true;
    cancelRegenerate.disabled = true;
    regenerate.textContent = 'Regenerating…';
    try {
        const response = await fetch(regenerate.dataset.endpoint, { method: 'POST', headers: { 'X-CSRFToken': csrfToken } });
        const result = await response.json();
        if (!response.ok || !result.success) throw new Error(result.error || 'Could not regenerate the API key.');
        apiKey.value = result.api_key;
        toggleVisibility(false);
        regenerateDialog.close();
        notifyUser('API key regenerated.');
    } catch (error) {
        errorText.textContent = error.message || 'Could not regenerate the API key.';
    } finally {
        regenerate.disabled = false;
        cancelRegenerate.disabled = false;
        regenerate.textContent = 'Regenerate key';
    }
});
