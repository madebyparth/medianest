const like = document.getElementById('like-file');
const fileId = like.dataset.id;

async function countEvent(endpoint) {
    const response = await fetch(endpoint, { method: 'POST', headers: { 'X-CSRFToken': csrfToken } });
    const result = await response.json();
    if (!response.ok || !result.success) throw new Error('Request failed.');
    return result;
}

function marked(name) {
    try { return localStorage.getItem(name + '_' + fileId) === 'true'; }
    catch { return false; }
}

function mark(name) {
    try { localStorage.setItem(name + '_' + fileId, 'true'); }
    catch { /* The current page still reflects the recorded action. */ }
}

if (!marked('viewed')) {
    countEvent(like.dataset.view).then(() => {
        mark('viewed');
        const counter = document.getElementById('view-count');
        counter.textContent = Number(counter.textContent) + 1;
    }).catch(() => {});
}

if (marked('liked')) like.setAttribute('aria-pressed', 'true');
like.addEventListener('click', async () => {
    if (like.getAttribute('aria-pressed') === 'true') return;
    like.disabled = true;
    try {
        const result = await countEvent(like.dataset.like);
        document.getElementById('like-count').textContent = result.likes;
        like.setAttribute('aria-pressed', 'true');
        mark('liked');
    } catch {
        notifyUser('Could not like this file. Try again.');
    } finally {
        like.disabled = false;
    }
});
