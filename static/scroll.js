(() => {
    const preference = matchMedia('(prefers-reduced-motion: reduce)');
    let scroll;

    function updateScrolling() {
        if (preference.matches) {
            scroll?.destroy();
            scroll = undefined;
        } else if (!scroll && window.Lenis) {
            scroll = new window.Lenis({
                autoRaf: true,
                anchors: true,
                stopInertiaOnNavigate: true,
                lerp: 0.13,
                prevent: element => element.matches('dialog, textarea, .table-scroll, pre')
            });
        }
    }

    updateScrolling();
    preference.addEventListener('change', updateScrolling);
})();
