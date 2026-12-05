(() => {
    const key = 'medianest-theme';
    const deviceTheme = matchMedia('(prefers-color-scheme: dark)');
    const root = document.documentElement;
    const toolbarColor = document.querySelector('meta[name="theme-color"]');
    let preference = 'system';

    function readPreference() {
        try {
            const saved = localStorage.getItem(key);
            return saved === 'light' || saved === 'dark' ? saved : 'system';
        } catch {
            return 'system';
        }
    }

    function applyTheme() {
        const theme = preference === 'system' ? (deviceTheme.matches ? 'dark' : 'light') : preference;
        root.dataset.theme = theme;
        toolbarColor.content = theme === 'dark' ? '#131118' : '#faf9fd';
    }

    preference = readPreference();
    applyTheme();
    deviceTheme.addEventListener('change', applyTheme);

    document.addEventListener('DOMContentLoaded', () => {
        const picker = document.querySelector('.theme-picker');
        const summary = picker.querySelector('summary');
        const options = Array.from(picker.querySelectorAll('input'));
        const syncOptions = () => options.forEach(option => {
            option.checked = option.value === preference;
        });

        syncOptions();
        picker.addEventListener('change', event => {
            preference = event.target.value;
            applyTheme();
            try {
                localStorage.setItem(key, preference);
            } catch {
                // The choice still applies to this page when storage is unavailable.
            }
        });

        document.addEventListener('click', event => {
            if (!picker.contains(event.target)) picker.open = false;
        });
        document.addEventListener('keydown', event => {
            if (event.key === 'Escape' && picker.open) {
                picker.open = false;
                summary.focus();
            }
        });
        window.addEventListener('storage', event => {
            if (event.key !== key && event.key !== null) return;
            preference = readPreference();
            applyTheme();
            syncOptions();
        });
    });
})();
