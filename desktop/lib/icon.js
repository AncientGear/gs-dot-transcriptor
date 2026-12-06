'use strict';

// Tray icon, embedded so no asset download or build step is needed: a 32x32
// anti-aliased pink dot (#f095c8, the same colour the web UI uses).
// Generated offline with zlib; 238 bytes.

const { nativeImage } = require('electron');

const TRAY_PNG_BASE64 =
  'iVBORw0KGgoAAAANSUhEUgAAACAAAAAgCAYAAABzenr0AAAAtUlEQVR42u2XwQ2AIAxFnYCt2IEZ2IEduLgKM8g2boAlqRcOgAhtY2zyLkbzP9KWsm1/PIxzPxSgAQs4xOIztVLYAAFIDfI7ZqZwXlnsEC7J3+i34m5AuMSNivsJ4jeeY+VjfwL3PC1C9xiICw3EnlJLizE1A4HAQKh1uESEok6+djJiP6cyYKlqv78nSDDAvgXsSchbhuyNSEQrZj+MRBzH7AOJiJFMxFAqYiwXcTERczX7bFzoe8RuR/TpTAAAAABJRU5ErkJggg==';

function createTrayIcon() {
  const image = nativeImage.createFromDataURL(`data:image/png;base64,${TRAY_PNG_BASE64}`);
  // GTK/AppIndicator status icons are ~22 px.
  return image.resize({ width: 22, height: 22, quality: 'best' });
}

module.exports = { createTrayIcon };
