"""
Target.com selectors. Target uses `data-test` attributes that are tuong doi on dinh
hon class, nhung van co the doi. Moi action co 1 list selectors fallback, thu lan luot.

Cach test: mo target.com -> F12 -> dan selector vao Console:
    document.querySelector('[data-test="shipItButton"]')
Neu ra element thi OK. Neu null thi Target da doi -> them selector moi vao day.
"""

# ===== PDP (Product Detail Page) =====
PDP_URL_PATTERN = "https://www.target.com/p/-/A-{tcin}"

# Nut "Add to cart" cho ship-to-home. Target co nhieu variant tuy san pham:
PDP_ADD_TO_CART_SHIP = [
    '[data-test="shipItButton"]',
    '[data-test="shippingButton"]',
    '[data-test="addToCartButton"]',
    'button[data-test*="addToCart"][data-test*="ship" i]',
]

# Nut add to cart cho pickup (chua xai trong v1)
PDP_ADD_TO_CART_PICKUP = [
    '[data-test="orderPickupButton"]',
    '[data-test="pickUpButton"]',
]

# Quantity selector
PDP_QTY_INPUT = ['[data-test="qtyInput"]', 'input[id*="qty"]']
PDP_QTY_PLUS = ['[data-test="qtyPlus"]']

# Out of stock indicator — neu thay element nay thi bo qua signal
PDP_OOS_INDICATORS = [
    '[data-test="oosDeliveryOption"]',
    '[data-test="outOfStockMessage"]',
    'text=/out of stock/i',
    'text=/sold out/i',
]

PDP_PRICE = ['[data-test="product-price"]']

# ===== After add-to-cart modal =====
# Sau khi click ATC, Target hien modal "Added to cart". Click "View cart & check out".
ATC_MODAL_VIEW_CART = [
    '[data-test="content-wrapper"] a[href*="/co-cart"]',
    'a[href="/co-cart"]',
    '[data-test="goToCartButton"]',
    'text=/view cart.*check ?out/i',
]

# Modal co the offer pickup as default. Neu thay nut "ship" trong modal thi click no.
ATC_MODAL_SHIP_OPTION = [
    '[data-test="modalShipItButton"]',
    'button:has-text("Ship it")',
]

# ===== Cart page =====
CART_URL = "https://www.target.com/co-cart"
CART_CHECKOUT_BUTTON = [
    '[data-test="checkout-button"]',
    'button[data-test*="checkout" i]',
    'a[href*="/co-checkout"]',
]

# ===== Shipping page =====
SHIPPING_URL_PATTERN = "/co-checkout"  # URL chua chuoi nay
SHIPPING_SAVE_CONTINUE = [
    '[data-test="save-and-continue-button"]',
    '[data-test="shipping-save-button"]',
    'button:has-text("Save & continue")',
    'button:has-text("Continue to payment")',
]

# ===== Payment page (STOP HERE) =====
# Nhan dien dang o trang payment thi dung lai.
PAYMENT_PAGE_INDICATORS = [
    '[data-test="payment-form"]',
    '[data-test="paymentCard"]',
    '[data-test="cvvInput"]',
    'input[name="cvv"]',
    'text=/payment.*method/i',
    'text=/credit.*debit.*card/i',
]

# URL pattern khi vao trang payment
PAYMENT_URL_PATTERNS = ["/co-payment", "payment"]

# ===== Login wall =====
LOGIN_WALL_INDICATORS = [
    '[data-test="accountNav-signIn"]',
    'input[id="login"]',
    'text=/sign in to your account/i',
]
