document.addEventListener("DOMContentLoaded", () => {
  const logoInput = document.getElementById("logo");
  const logoPreview = document.getElementById("logo-preview");
  const removeLogo = document.getElementById("remove_logo");
  const suggestButton = document.getElementById("suggest-logo-colors");
  const message = document.getElementById("logo-color-message");
  const colorInputs = [
    document.getElementById("academy_primary_color"),
    document.getElementById("academy_accent_color"),
  ];
  let previewUrl = null;

  if (!logoInput || !logoPreview || !suggestButton) return;

  const updateColorLabel = input => {
    const label = document.querySelector(`[data-color-for="${input.id}"]`);
    if (label) label.textContent = input.value.toUpperCase();
  };
  colorInputs.forEach(input => {
    input.addEventListener("input", () => updateColorLabel(input));
  });

  logoInput.addEventListener("change", () => {
    const file = logoInput.files[0];
    if (!file) return;
    if (previewUrl) URL.revokeObjectURL(previewUrl);
    previewUrl = URL.createObjectURL(file);
    logoPreview.src = previewUrl;
    logoPreview.hidden = false;
    suggestButton.disabled = false;
    if (removeLogo) removeLogo.checked = false;
    message.textContent = "Logo preview updated. You can suggest colors before saving.";
  });

  if (removeLogo) {
    removeLogo.addEventListener("change", () => {
      logoPreview.hidden = removeLogo.checked;
      suggestButton.disabled = removeLogo.checked;
    });
  }

  const hueOf = ([red, green, blue]) => {
    const values = [red, green, blue].map(value => value / 255);
    const maximum = Math.max(...values);
    const minimum = Math.min(...values);
    const delta = maximum - minimum;
    if (!delta) return 0;
    let hue;
    if (maximum === values[0]) hue = ((values[1] - values[2]) / delta) % 6;
    else if (maximum === values[1]) hue = (values[2] - values[0]) / delta + 2;
    else hue = (values[0] - values[1]) / delta + 4;
    return hue * 60;
  };

  const colorDistance = (first, second) => {
    const difference = Math.abs(hueOf(first) - hueOf(second));
    return Math.min(difference, 360 - difference);
  };

  suggestButton.addEventListener("click", async () => {
    message.textContent = "Analyzing logo colors…";
    try {
      if (!logoPreview.src || logoPreview.hidden) throw new Error("Upload or keep a logo to suggest colors.");
      const image = new Image();
      image.src = logoPreview.src;
      await image.decode();

      const scale = Math.min(1, 72 / Math.max(image.naturalWidth, image.naturalHeight));
      const canvas = document.createElement("canvas");
      canvas.width = Math.max(1, Math.round(image.naturalWidth * scale));
      canvas.height = Math.max(1, Math.round(image.naturalHeight * scale));
      const context = canvas.getContext("2d", {willReadFrequently: true});
      if (!context) throw new Error("Could not read the logo image in this browser.");
      context.drawImage(image, 0, 0, canvas.width, canvas.height);

      const pixels = context.getImageData(0, 0, canvas.width, canvas.height).data;
      const buckets = new Map();
      for (let index = 0; index < pixels.length; index += 4) {
        const red = pixels[index];
        const green = pixels[index + 1];
        const blue = pixels[index + 2];
        const maximum = Math.max(red, green, blue);
        const minimum = Math.min(red, green, blue);
        if (pixels[index + 3] < 128 || maximum < 35 || maximum > 247 || (maximum - minimum) / maximum < 0.18) continue;
        const key = [red, green, blue].map(value => Math.min(255, Math.round(value / 32) * 32)).join(",");
        const bucket = buckets.get(key) || {count: 0, red: 0, green: 0, blue: 0};
        bucket.count += 1;
        bucket.red += red;
        bucket.green += green;
        bucket.blue += blue;
        buckets.set(key, bucket);
      }

      const palette = [...buckets.values()]
        .sort((first, second) => second.count - first.count)
        .map(bucket => [
          Math.round(bucket.red / bucket.count),
          Math.round(bucket.green / bucket.count),
          Math.round(bucket.blue / bucket.count),
        ]);
      if (!palette.length) throw new Error("No strong logo colors found. Choose colors manually.");

      const primary = palette[0];
      const accent = palette.find(color => colorDistance(primary, color) >= 35) || palette[1] || primary;
      [primary, accent].forEach((color, index) => {
        colorInputs[index].value = `#${color.map(channel => channel.toString(16).padStart(2, "0")).join("")}`;
        updateColorLabel(colorInputs[index]);
      });
      message.textContent = "Suggested colors are ready. Adjust them if needed, then save branding.";
    } catch (error) {
      message.textContent = error.message || "Could not suggest colors from this logo.";
    }
  });
});
