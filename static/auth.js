const countrySelect = document.getElementById('country-select');

if (countrySelect) {
    const applyCountry = () => {
        const code = countrySelect.selectedOptions[0].dataset.code;
        document.getElementById('country-input').value = code;
        document.getElementById('phone-prefix').textContent = code;
    };
    let countryChanged = false;
    countrySelect.addEventListener('change', () => {
        countryChanged = true;
        applyCountry();
    });
    const initialCode = countrySelect.dataset.initialCode;
    const initialOption = Array.from(countrySelect.options).find(option => option.dataset.code === initialCode);
    if (initialOption) {
        countrySelect.value = initialOption.value;
        applyCountry();
    }
    if (!initialCode) fetch('https://ipapi.co/json/')
        .then(response => response.json())
        .then(location => {
            if (countryChanged || !Array.from(countrySelect.options).some(option => option.value === location.country_code)) return;
            countrySelect.value = location.country_code;
            applyCountry();
        })
        .catch(() => {});
}

const passwordToggle = document.getElementById('password-toggle');
passwordToggle?.addEventListener('click', () => {
    const password = document.getElementById('password');
    const hide = password.type === 'text';
    password.type = hide ? 'password' : 'text';
    const label = hide ? 'Show password' : 'Hide password';
    passwordToggle.setAttribute('aria-label', label);
    passwordToggle.setAttribute('aria-pressed', String(!hide));
    passwordToggle.title = label;
});

const otp = document.getElementById('otp');
if (otp) {
    const form = document.getElementById('otp-form');
    const verify = document.getElementById('verify-code');
    otp.addEventListener('input', () => {
        otp.value = otp.value.replace(/\D/g, '').slice(0, 6);
        if (otp.value.length === 6) form.requestSubmit();
    });
    form.addEventListener('submit', () => {
        verify.disabled = true;
        verify.textContent = 'Verifying…';
    });
    const resend = document.getElementById('resend-code');
    resend.addEventListener('click', async () => {
        resend.disabled = true;
        resend.textContent = 'Sending…';
        try {
            const response = await fetch(resend.dataset.endpoint, { method: 'POST', headers: { 'X-CSRFToken': csrfToken } });
            const result = await response.json();
            if (!response.ok || !result.success) throw new Error(result.message || 'Could not send a new code.');
            notifyUser('A new verification code was sent.');
        } catch (error) {
            notifyUser(error.message || 'Could not send a new code.');
        } finally {
            resend.textContent = 'Resend code';
            resend.disabled = false;
        }
    });
}
