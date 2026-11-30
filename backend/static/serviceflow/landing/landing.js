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

const hero = document.querySelector(".hero-visual");
const parallax = matchMedia("(min-width: 1024px) and (pointer: fine) and (prefers-reduced-motion: no-preference)");
if (hero && "IntersectionObserver" in window) {
  let inView = false;
  let frame = 0;
  const update = () => {
    if (frame || !inView || !parallax.matches) return;
    frame = requestAnimationFrame(() => {
      frame = 0;
      const offset = Math.min(15, Math.max(-15, hero.getBoundingClientRect().top * -0.045));
      hero.style.setProperty("--parallax", `${offset}px`);
    });
  };
  new IntersectionObserver(([entry]) => {
    inView = entry.isIntersecting;
    update();
  }).observe(hero);
  window.addEventListener("scroll", update, { passive: true });
  parallax.addEventListener("change", () => {
    if (!parallax.matches) hero.style.removeProperty("--parallax");
    update();
  });
}
