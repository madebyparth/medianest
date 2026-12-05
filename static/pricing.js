const checkout = document.getElementById('billing-checkout');
let country = checkout?.dataset.country || 'US';
const checkoutButton = document.getElementById('checkout-button');

fetch('https://ipapi.co/json/')
    .then(response => response.json())
    .then(location => {
        if (!location.country_code || checkoutButton?.disabled) return;
        country = location.country_code;
        document.querySelectorAll('[data-price]').forEach(element => {
            element.textContent = country === 'IN' ? element.dataset.inr : element.dataset.usd;
        });
    })
    .catch(() => {});

checkoutButton?.addEventListener('click', async () => {
    const buttonContent = Array.from(checkoutButton.childNodes);
    const checkoutError = document.getElementById('checkout-error');
    const { key, order, verify, dashboard, name, phone } = checkoutButton.dataset;
    const restore = (message = '') => {
        checkoutButton.replaceChildren(...buttonContent);
        checkoutButton.disabled = false;
        checkoutError.textContent = message;
    };
    const post = async (url, body) => {
        const response = await fetch(url, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken },
            body: JSON.stringify(body)
        });
        const data = await response.json();
        if (!response.ok || data.error) throw new Error(data.error || 'Checkout could not be completed.');
        return data;
    };

    checkoutButton.disabled = true;
    checkoutButton.textContent = 'Opening checkout…';
    checkoutError.textContent = '';
    try {
        if (typeof Razorpay !== 'function' || !key) throw new Error('Checkout is unavailable right now.');
        const payment = await post(order, { country_code: country });
        let verifying = false;
        const gateway = new Razorpay({
            key,
            amount: payment.amount,
            currency: payment.currency,
            order_id: payment.id,
            name: 'MediaNest',
            description: 'MediaNest Premium',
            prefill: { name, contact: phone },
            theme: { color: '#5839cf' },
            modal: { ondismiss: () => { if (!verifying) restore(); } },
            handler: async receipt => {
                verifying = true;
                checkoutButton.textContent = 'Verifying payment…';
                try {
                    const result = await post(verify, receipt);
                    if (!result.success) throw new Error('Payment could not be verified.');
                    location.assign(dashboard);
                } catch (error) {
                    restore(error.message);
                }
            }
        });
        gateway.open();
    } catch (error) {
        restore(error.message || 'Checkout could not be opened.');
    }
});
