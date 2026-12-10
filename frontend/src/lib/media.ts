/**
 * 媒体处理：只在浏览器端做压缩，后端不做缩略图（决策 8），也不接收未压缩的大图（上限 1MB）。
 *
 * 压缩口径与 PRD §3.2 一致：长边 1280px、JPEG 质量 0.7；失败就原样上传，交给后端 413 兜底。
 */

const MAX_EDGE = 1280
const QUALITY = 0.7

export async function compressImage(
  file: File,
  maxEdge: number = MAX_EDGE,
  quality: number = QUALITY,
): Promise<Blob> {
  if (!file.type.startsWith('image/')) return file

  try {
    const bitmap = await createImageBitmap(file)
    const scale = Math.min(1, maxEdge / Math.max(bitmap.width, bitmap.height))
    const width = Math.max(1, Math.round(bitmap.width * scale))
    const height = Math.max(1, Math.round(bitmap.height * scale))

    const canvas = document.createElement('canvas')
    canvas.width = width
    canvas.height = height
    const ctx = canvas.getContext('2d')
    if (!ctx) return file
    ctx.drawImage(bitmap, 0, 0, width, height)
    bitmap.close?.()

    const blob = await new Promise<Blob | null>((resolve) => {
      canvas.toBlob(resolve, 'image/jpeg', quality)
    })
    return blob ?? file
  } catch {
    // HEIC 等解码不了的格式：原样上传，后端按 content-type 校验
    return file
  }
}

/** 录音上限（PRD §3.2：≤60 秒） */
export const MAX_AUDIO_SECONDS = 60
