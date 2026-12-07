'use strict';

// Permission policy for the overlay (S2, R1-002).
//
// The panel is the daemon's own web UI, so it may use the microphone and the
// screen -- but only when (a) the daemon proved it holds the access key, (b) the
// request comes from the daemon's origin, and (c) what is asked for is audio:
// the camera ('video') is never granted, and no other permission is either.
//
// Electron passes the requested kinds as `details.mediaTypes` (array) to the
// request handler and as `details.mediaType` (singular, 'audio' | 'video' |
// 'unknown') to the synchronous check handler, so both are read here (F3).

const MEDIA_PERMISSIONS = new Set(['media', 'display-capture']);

function sameOrigin(rawUrl, baseUrl) {
  try {
    return new URL(rawUrl).origin === new URL(baseUrl).origin;
  } catch {
    return false;
  }
}

/**
 * The media kinds Electron reports, from either `mediaTypes` (array) or the
 * singular `mediaType` of the permission check handler.
 */
function mediaTypes(details) {
  if (!details) return [];
  const types = [];
  if (Array.isArray(details.mediaTypes)) {
    types.push(...details.mediaTypes.map((type) => String(type).toLowerCase()));
  }
  if (typeof details.mediaType === 'string' && details.mediaType.trim()) {
    types.push(details.mediaType.trim().toLowerCase());
  }
  return types;
}

function requestsCamera(details) {
  return mediaTypes(details).includes('video');
}

/**
 * @returns {{allowed: boolean, reason: string}}
 */
function permissionDecision({ permission, details, requestingUrl, trusted, baseUrl }) {
  const origin = requestingUrl || (details && (details.requestingUrl || details.securityOrigin)) || '';
  if (!trusted) return { allowed: false, reason: 'el daemon no está verificado con la clave' };
  if (!MEDIA_PERMISSIONS.has(permission)) return { allowed: false, reason: `permiso no permitido: ${permission}` };
  if (!sameOrigin(origin, baseUrl)) return { allowed: false, reason: `origen no autorizado: ${origin}` };
  if (permission === 'media' && requestsCamera(details)) {
    return { allowed: false, reason: 'la cámara (vídeo) no se concede' };
  }
  return { allowed: true, reason: 'ok' };
}

module.exports = { MEDIA_PERMISSIONS, mediaTypes, permissionDecision, requestsCamera, sameOrigin };
