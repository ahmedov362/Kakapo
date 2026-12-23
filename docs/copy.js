const status = document.getElementById("copy-status");

if (navigator.clipboard?.writeText) {
  for (const button of document.querySelectorAll("[data-copy]")) {
    const code = document.getElementById(button.dataset.copy);
    let resetTimer;
    button.hidden = false;
    button.addEventListener("click", async () => {
      clearTimeout(resetTimer);
      try {
        await navigator.clipboard.writeText(code.textContent);
        button.textContent = "Copied";
        status.textContent = "Command copied to clipboard.";
      } catch {
        button.textContent = "Copy failed";
        status.textContent = "Clipboard unavailable. Select and copy the command manually.";
      }
      resetTimer = setTimeout(() => {
        button.textContent = "Copy";
        status.textContent = "";
      }, 2500);
    });
  }
}
