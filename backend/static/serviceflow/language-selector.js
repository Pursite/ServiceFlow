"use strict";

const languageSelector = document.querySelector(".language-selector");
if (languageSelector) {
  languageSelector.addEventListener("keydown", (event) => {
    if (event.key !== "Escape" || !languageSelector.open) return;
    languageSelector.open = false;
    languageSelector.querySelector("summary").focus();
  });
  document.addEventListener("click", (event) => {
    if (languageSelector.open && !languageSelector.contains(event.target)) languageSelector.open = false;
  });
}
