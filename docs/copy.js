const status = document.getElementById("copy-status");

for (const button of document.querySelectorAll("[data-copy]")) {
  const code = document.getElementById(button.dataset.copy);
  let resetTimer;
  button.addEventListener("click", async () => {
    clearTimeout(resetTimer);
    const selection = window.getSelection();
    const range = document.createRange();
    range.selectNodeContents(code);
    try {
      if (!navigator.clipboard?.writeText) throw new Error("Clipboard unavailable");
      await navigator.clipboard.writeText(code.textContent);
      button.textContent = "Copied";
      status.textContent = "Command copied to clipboard.";
    } catch {
      selection.removeAllRanges();
      selection.addRange(range);
      button.textContent = "Selected";
      status.textContent = "Command selected. Use your device’s copy shortcut or menu.";
    }
    resetTimer = setTimeout(() => {
      button.textContent = "Copy";
      status.textContent = "";
    }, 2500);
  });
}
