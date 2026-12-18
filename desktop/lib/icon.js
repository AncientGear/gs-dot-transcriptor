'use strict';

// App icons, rendered from design/app-icon/03-dos-burbujas.html (two speech
// bubbles, EN→ES) into desktop/assets:
//   tray.png             44x44 simplified tray glyph (shown at 22 px, 2x for HiDPI)
//   gs-transcriptor.png  256x256 app icon (window/dock, Linux menu entry)
// If an asset is missing, the original 32x32 pink dot keeps the shell usable.

const path = require('node:path');
const { nativeImage } = require('electron');

const ASSETS = path.join(__dirname, '..', 'assets');
const FALLBACK_PNG_BASE64 =
  'iVBORw0KGgoAAAANSUhEUgAAACAAAAAgCAYAAABzenr0AAAAtUlEQVR42u2XwQ2AIAxFnYCt2IEZ2IEduLgKM8g2boAlqRcOgAhtY2zyLkbzP9KWsm1/PIxzPxSgAQs4xOIztVLYAAFIDfI7ZqZwXlnsEC7J3+i34m5AuMSNivsJ4jeeY+VjfwL3PC1C9xiICw3EnlJLizE1A4HAQKh1uESEok6+djJiP6cyYKlqv78nSDDAvgXsSchbhuyNSEQrZj+MRBzH7AOJiJFMxFAqYiwXcTERczX7bFzoe8RuR/TpTAAAAABJRU5ErkJggg==';

function load(file) {
  const image = nativeImage.createFromPath(path.join(ASSETS, file));
  return image.isEmpty() ? nativeImage.createFromDataURL(`data:image/png;base64,${FALLBACK_PNG_BASE64}`) : image;
}

function createTrayIcon() {
  // GTK/AppIndicator status icons are ~22 px.
  return load('tray.png').resize({ width: 22, height: 22, quality: 'best' });
}

function createAppIcon() {
  return load('gs-transcriptor.png');
}

module.exports = { createAppIcon, createTrayIcon };
