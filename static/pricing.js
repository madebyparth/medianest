const checkoutButton = document.getElementById('checkout-button');
const receiptKey = 'medianest-pending-payment';
let pendingReceipt;
const checkoutLabel = checkoutButton ? Array.from(checkoutButton.childNodes) : [];

function rememberReceipt(receipt) {
    pendingReceipt = receipt;
    try {
        if (receipt) sessionStorage.setItem(receiptKey, JSON.stringify(receipt));
        else sessionStorage.removeItem(receiptKey);
    } catch {
        // Verification can still be retried in the current page.
    }
}

if (checkoutButton) {
    try {
        pendingReceipt = JSON.parse(sessionStorage.getItem(receiptKey));
    } catch {
        pendingReceipt = undefined;
    }
    if (pendingReceipt) checkoutButton.textContent = 'Retry payment verification';
}

if (!checkoutButton) {
    fetch('https://ipapi.co/json/')
        .then(response => response.json())
        .then(location => {
            if (!location.country_code) return;
            document.querySelectorAll('[data-price]').forEach(element => {
                element.textContent = location.country_code === 'IN' ? element.dataset.inr : element.dataset.usd;
            });
        })
        .catch(() => {});
}

checkoutButton?.addEventListener('click', async () => {
    const checkoutError = document.getElementById('checkout-error');
    const { key, order, verify, dashboard, name, phone } = checkoutButton.dataset;
    const restore = (message = '') => {
        if (pendingReceipt) checkoutButton.textContent = 'Retry payment verification';
        else checkoutButton.replaceChildren(...checkoutLabel);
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
        if (!response.ok || data.error) {
            const error = new Error(data.error || 'Checkout could not be completed.');
            error.status = response.status;
            throw error;
        }
        return data;
    };
    const verifyReceipt = async () => {
        checkoutButton.textContent = 'Verifying payment…';
        for (const delay of [0, 1000, 2000, 4000, 8000]) {
            if (delay) await new Promise(resolve => setTimeout(resolve, delay));
            try {
                const result = await post(verify, pendingReceipt);
                if (!result.success) throw new Error('Payment could not be verified.');
                rememberReceipt(undefined);
                location.assign(dashboard);
                return;
            } catch (error) {
                if (error.status !== 409) {
                    if (error.status === 400 || error.status === 404) rememberReceipt(undefined);
                    restore(error.message);
                    return;
                }
            }
        }
        restore('Your payment is awaiting capture. Retry verification shortly.');
    };

    checkoutButton.disabled = true;
    checkoutButton.textContent = 'Opening checkout…';
    checkoutError.textContent = '';
    try {
        if (pendingReceipt) {
            await verifyReceipt();
            return;
        }
        if (typeof Razorpay !== 'function' || !key) throw new Error('Checkout is unavailable right now.');
        const payment = await post(order, {});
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
                rememberReceipt(receipt);
                await verifyReceipt();
            }
        });
        gateway.open();
    } catch (error) {
        restore(error.message || 'Checkout could not be opened.');
    }
});
