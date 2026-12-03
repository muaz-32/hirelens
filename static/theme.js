// Runs before first paint (not deferred) so a stored theme override never flashes.
// No stored value means "follow the system": the meta keeps "light dark".
try {
  var t = localStorage.getItem("hirelens-theme");
  if (t === "light" || t === "dark") document.querySelector('meta[name="color-scheme"]').content = t;
} catch (e) { /* storage blocked: follow the system setting */ }
