// Accept only the bounded JPEG format returned by the authenticated preview API.
// The image goes to a local download; it is never uploaded or stored in web storage.
export function saveCameraPhoto(image, capturedAt) {
  const prefix = 'data:image/jpeg;base64,';
  if (typeof image !== 'string' || !image.startsWith(prefix)) throw new Error('画面格式无效，未保存照片');
  const encoded = image.slice(prefix.length);
  if (!encoded || encoded.length > 131072 || !/^[A-Za-z0-9+/]+={0,2}$/.test(encoded)) throw new Error('画面格式无效，未保存照片');
  let bytes;
  try { bytes = Uint8Array.from(atob(encoded), char => char.charCodeAt(0)); }
  catch { throw new Error('画面格式无效，未保存照片'); }
  if (bytes.length < 4 || bytes.length > 98304 || bytes[0] !== 0xff || bytes[1] !== 0xd8
      || bytes[bytes.length - 2] !== 0xff || bytes[bytes.length - 1] !== 0xd9) throw new Error('画面格式无效，未保存照片');
  const timestamp = Number(capturedAt);
  if (!Number.isFinite(timestamp) || timestamp <= 0 || timestamp > Date.now() + 60000 || Date.now() - timestamp > 120000)
    throw new Error('画面时间已失效，请重新拍照');
  const url = URL.createObjectURL(new Blob([bytes], { type: 'image/jpeg' }));
  const link = document.createElement('a');
  link.href = url;
  link.download = `pet-photo-${new Date(timestamp).toISOString().replace(/[:.]/g, '-')}.jpg`;
  document.body.appendChild(link);
  try { link.click(); }
  finally { link.remove(); setTimeout(() => URL.revokeObjectURL(url), 1000); }
}
