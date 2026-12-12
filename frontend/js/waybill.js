// Carry only a one-use intent between same-origin pages. No file or URL is accepted.
const intentKey = "pii_masking_try_waybill";
const buttons = document.querySelectorAll("[data-try-waybill]");

for (const button of buttons) {
  button.addEventListener("click", () => {
    buttons.forEach(item => item.disabled = true);
    try {
      sessionStorage.setItem(intentKey, "1");
      location.assign("./#waybill");
    } catch {
      buttons.forEach(item => item.disabled = false);
      button.textContent = "브라우저 저장소를 허용한 뒤 다시 시도하세요";
    }
  });
}

if (buttons.length) {
  window.addEventListener("pageshow", () => buttons.forEach(item => item.disabled = false));
}

export function consumeWaybillIntent() {
  const requested = location.hash === "#waybill";
  if (requested) history.replaceState(history.state, "", location.pathname + location.search);
  try {
    const pending = sessionStorage.getItem(intentKey) === "1";
    sessionStorage.removeItem(intentKey);
    return requested && pending;
  } catch {
    return false;
  }
}
