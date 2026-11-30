"use strict";

const languageSelector = document.querySelector(".landing-language");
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

for (const image of document.querySelectorAll("img[data-fallback]")) {
  const fallback = () => {
    image.removeAttribute("srcset");
    if (image.getAttribute("src") !== image.dataset.fallback) image.src = image.dataset.fallback;
  };
  image.addEventListener("error", fallback, { once: true });
  if (image.complete && !image.naturalWidth) fallback();
}

if ("IntersectionObserver" in window && !matchMedia("(prefers-reduced-motion: reduce)").matches) {
  const reveal = new IntersectionObserver((entries) => {
    for (const entry of entries) {
      if (!entry.isIntersecting) continue;
      entry.target.classList.add("visible");
      reveal.unobserve(entry.target);
    }
  }, { threshold: 0.14 });
  document.querySelectorAll("[data-reveal]").forEach((element) => reveal.observe(element));
}
