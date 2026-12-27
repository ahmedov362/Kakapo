const status = document.getElementById("copy-status");

const russian = document.documentElement.lang === "ru";
const labels = russian
  ? {copied: "Скопировано", selected: "Выделено", success: "Команда скопирована.", fallback: "Команда выделена. Скопируй её через меню или сочетание клавиш."}
  : {copied: "Copied", selected: "Selected", success: "Command copied to clipboard.", fallback: "Command selected. Use your device’s copy shortcut or menu."};

for (const button of document.querySelectorAll("[data-copy]")) {
  const code = document.getElementById(button.dataset.copy);
  const initialLabel = button.textContent;
  let resetTimer;
  button.addEventListener("click", async () => {
    clearTimeout(resetTimer);
    const selection = window.getSelection();
    const range = document.createRange();
    range.selectNodeContents(code);
    try {
      if (!navigator.clipboard?.writeText) throw new Error("Clipboard unavailable");
      await navigator.clipboard.writeText(code.textContent);
      button.textContent = labels.copied;
      status.textContent = labels.success;
    } catch {
      selection.removeAllRanges();
      selection.addRange(range);
      button.textContent = labels.selected;
      status.textContent = labels.fallback;
    }
    resetTimer = setTimeout(() => {
      button.textContent = initialLabel;
      status.textContent = "";
    }, 2500);
  });
}
