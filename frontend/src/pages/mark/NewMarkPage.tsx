import { useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router'
import { CircleStop, ImagePlus, MapPin, Mic, Plus } from 'lucide-react'
import { MobileShell, NavText } from '@/components/layout/MobileShell'
import {
  AudioBar,
  Button,
  Modal,
  PhotoGrid,
  SegmentedControl,
  TextArea,
  TextButton,
} from '@/components/ui'
import LandingPointSheet, { type LandingChoice } from '@/components/map/LandingPointSheet'
import { useStore } from '@/lib/store'
import { ApiError, upload } from '@/lib/api'
import { compressImage, MAX_AUDIO_SECONDS } from '@/lib/media'
import { MAP_CENTER } from '@/lib/amap'
import { KEYPOINT_TYPE_LABEL, type MarkKind } from '@/lib/mock/types'
import { formatLngLat } from '@/lib/format'
import { cn } from '@/lib/cn'

/** 画板 5 的示例文案，作为描述默认值（计数器按实际长度实时算，不硬编码） */
const DEFAULT_DESC = 'K318+600 处管线上方发现第三方施工取土，已现场制止并拍照留证'

const DEFAULT_LNG = MAP_CENTER[0]
const DEFAULT_LAT = MAP_CENTER[1]

interface AudioDraft {
  url: string
  duration: number
  size: number
}

/** 画板 5「添加标记 · 表单」。路由 /mark/new，可带 ?lng=&lat=&src=&keypointId=；带 ?edit=<id> 时为编辑态 */
export default function NewMarkPage() {
  const navigate = useNavigate()
  const [params] = useSearchParams()
  const { marks, keypoints, ready, createMark, updateMark, toast } = useStore()

  const editId = params.get('edit') ?? undefined
  const editing = editId ? marks.find((m) => m.id === editId) : undefined
  /** 深链/刷新进编辑态时，store 还在拉数据：先别用「新建」的默认值初始化表单 */
  const editLoading = Boolean(editId) && !editing

  const [keypointId, setKeypointId] = useState<string | undefined>(
    editing?.keypointId ?? params.get('keypointId') ?? undefined,
  )
  const [lng, setLng] = useState(() => editing?.lng ?? (Number(params.get('lng')) || DEFAULT_LNG))
  const [lat, setLat] = useState(() => editing?.lat ?? (Number(params.get('lat')) || DEFAULT_LAT))
  const [src, setSrc] = useState<'current' | 'picked'>(() =>
    params.get('src') === 'current' ? 'current' : 'picked',
  )

  const [kind, setKind] = useState<MarkKind>(editing?.kind ?? 'alert')
  const [desc, setDesc] = useState(editing?.description ?? DEFAULT_DESC)
  const [photos, setPhotos] = useState<string[]>(editing?.photos ?? [])
  const [audio, setAudio] = useState<AudioDraft | null>(
    editing?.audio?.url
      ? { url: editing.audio.url, duration: editing.audio.duration, size: editing.audio.size ?? 0 }
      : null,
  )
  const [sheetOpen, setSheetOpen] = useState(false)
  const [confirmOpen, setConfirmOpen] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [uploading, setUploading] = useState(false)

  // 录音状态
  const [recording, setRecording] = useState(false)
  const [seconds, setSeconds] = useState(0)
  const recorderRef = useRef<MediaRecorder | null>(null)
  const chunksRef = useRef<Blob[]>([])
  const startedAtRef = useRef(0)
  const timerRef = useRef<number | null>(null)

  const cameraRef = useRef<HTMLInputElement>(null)
  const albumRef = useRef<HTMLInputElement>(null)

  /** 打开表单时的快照，用于「是否有改动」判断 */
  const initial = useRef({ kind, desc, photoCount: photos.length, audio, lng, lat })

  /**
   * 编辑态数据后到（深链、刷新、或 store 里还没有这条）时补一次表单填充。
   * 只在「首次拿到这条标记」时执行，避免编辑过程中被后台刷新覆盖。
   */
  const seededRef = useRef<string | null>(editing?.id ?? null)
  useEffect(() => {
    if (!editing || seededRef.current === editing.id) return
    seededRef.current = editing.id
    setKeypointId(editing.keypointId)
    setLng(editing.lng)
    setLat(editing.lat)
    setKind(editing.kind)
    setDesc(editing.description)
    setPhotos(editing.photos)
    const seededAudio = editing.audio?.url
      ? {
          url: editing.audio.url,
          duration: editing.audio.duration,
          size: editing.audio.size ?? 0,
        }
      : null
    setAudio(seededAudio)
    initial.current = {
      kind: editing.kind,
      desc: editing.description,
      photoCount: editing.photos.length,
      audio: seededAudio,
      lng: editing.lng,
      lat: editing.lat,
    }
  }, [editing])
  const keypoint = useMemo(
    () => keypoints.find((k) => k.id === keypointId),
    [keypoints, keypointId],
  )
  const canSubmit = desc.trim().length > 0 && !submitting && !uploading && !recording
  const dirty =
    kind !== initial.current.kind ||
    desc !== initial.current.desc ||
    photos.length !== initial.current.photoCount ||
    audio?.url !== initial.current.audio?.url ||
    lng !== initial.current.lng ||
    lat !== initial.current.lat

  const positionTitle = keypoint
    ? `关键点 ${keypoint.code} · ${KEYPOINT_TYPE_LABEL[keypoint.type]}`
    : src === 'current'
      ? '当前位置'
      : '此处（长按拾取）'

  // ---------------------------------------------------------------- 照片：选图 → 压缩 → 上传

  const pickPhotos = async (files: FileList | null) => {
    if (!files || files.length === 0) return
    const room = 9 - photos.length
    if (room <= 0) {
      toast('最多 9 张照片')
      return
    }

    setUploading(true)
    try {
      const urls: string[] = []
      for (const file of Array.from(files).slice(0, room)) {
        const compressed = await compressImage(file)
        urls.push(await upload(compressed, 'image'))
      }
      setPhotos((list) => [...list, ...urls])
    } catch (err) {
      toast(err instanceof ApiError ? err.message : '照片上传失败，请重试', 'danger')
    } finally {
      setUploading(false)
    }
  }

  // ---------------------------------------------------------------- 录音：MediaRecorder ≤60s

  const stopRecording = () => {
    const rec = recorderRef.current
    if (rec && rec.state !== 'inactive') rec.stop()
  }

  const startRecording = async () => {
    if (typeof MediaRecorder === 'undefined' || !navigator.mediaDevices?.getUserMedia) {
      toast('当前浏览器不支持录音，可跳过', 'danger')
      return
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true })
      const rec = new MediaRecorder(stream)
      chunksRef.current = []
      rec.ondataavailable = (event) => {
        if (event.data.size > 0) chunksRef.current.push(event.data)
      }
      rec.onstop = async () => {
        stream.getTracks().forEach((track) => track.stop())
        if (timerRef.current) {
          window.clearInterval(timerRef.current)
          timerRef.current = null
        }
        setRecording(false)

        const elapsed = Math.max(1, Math.round((Date.now() - startedAtRef.current) / 1000))
        const blob = new Blob(chunksRef.current, { type: rec.mimeType || 'audio/webm' })
        setSeconds(0)
        if (blob.size === 0) return
        try {
          const url = await upload(blob, 'audio')
          setAudio({ url, duration: elapsed, size: blob.size })
        } catch (err) {
          toast(err instanceof ApiError ? err.message : '录音上传失败', 'danger')
        }
      }

      recorderRef.current = rec
      startedAtRef.current = Date.now()
      rec.start()
      setRecording(true)
      setSeconds(0)
      timerRef.current = window.setInterval(() => {
        setSeconds((prev) => {
          const next = prev + 1
          if (next >= MAX_AUDIO_SECONDS) stopRecording()
          return Math.min(next, MAX_AUDIO_SECONDS)
        })
      }, 1000)
    } catch {
      // 拒绝授权 / 无设备：降级为「录音不可用」，不阻塞提交
      toast('麦克风不可用，已跳过录音', 'danger')
    }
  }

  // ---------------------------------------------------------------- 提交

  const submit = async () => {
    if (!canSubmit) return
    setSubmitting(true)

    const payload = {
      kind,
      lng,
      lat,
      description: desc.trim(),
      keypointId: keypoint?.id,
      photos,
      // 编辑态若原本已有录音且没换过，就不要重复追加（后端会 409）
      audio:
        audio && (!editing?.audio || audio.url !== editing.audio.url)
          ? { url: audio.url, duration: audio.duration, size: audio.size }
          : undefined,
    }

    if (editing) {
      const saved = await updateMark(editing.id, payload)
      setSubmitting(false)
      if (saved) {
        toast('标记已保存', 'success')
        navigate(`/marks/${editing.id}`)
      }
      return
    }

    const created = await createMark(payload)
    setSubmitting(false)
    if (created) {
      toast('标记已提交', 'success')
      navigate('/')
    }
  }

  const leave = () => {
    if (editing) {
      navigate(`/marks/${editing.id}`)
      return
    }
    navigate('/')
  }

  const requestCancel = () => {
    if (!dirty) {
      leave()
      return
    }
    setConfirmOpen(true)
  }

  const handleLanding = (choice: LandingChoice) => {
    setSheetOpen(false)
    if (choice.kind === 'keypoint') {
      navigate('/mark/new/keypoint')
      return
    }
    setKeypointId(undefined)
    setLng(choice.lng)
    setLat(choice.lat)
    setSrc(choice.kind)
  }

  return editLoading ? (
    <MobileShell title="编辑标记" left={<NavText tone="ink" onClick={() => navigate(-1)}>返回</NavText>}>
      <div className="grid place-items-center py-24 text-[13px] text-ink/50">
        {ready ? '未找到这条标记' : '正在加载标记…'}
      </div>
    </MobileShell>
  ) : (
    <MobileShell
      title={editing ? '编辑标记' : '新建标记'}
      left={
        <NavText tone="ink" onClick={requestCancel}>
          取消
        </NavText>
      }
      right={
        <button
          type="button"
          onClick={submit}
          disabled={!canSubmit}
          className={cn(
            'text-[14px] transition-colors duration-240',
            canSubmit ? 'text-info' : 'cursor-not-allowed text-info/40',
          )}
        >
          提交
        </button>
      }
    >
      <div className="flex flex-col gap-4 px-4 pb-[112px] pt-4">
        {/* 1. 标记类型 */}
        <section className="card p-4">
          <h3 className="text-[13px] font-medium text-ink">标记类型</h3>
          <SegmentedControl<MarkKind>
            className="mt-2.5"
            value={kind}
            onChange={setKind}
            options={[
              { value: 'alert', label: '警告', tone: 'alert' },
              { value: 'info', label: '普通信息', tone: 'info' },
            ]}
          />
          <p className="mt-2 text-[12px] leading-tight text-ink-2">
            警告与普通信息仅作分类，无处理流程
          </p>
        </section>

        {/* 2. 位置 */}
        <section className="card p-4">
          <h3 className="text-[13px] font-medium text-ink">位置</h3>
          <div className="mt-2.5 flex items-center gap-2">
            <MapPin size={16} strokeWidth={1.9} className="shrink-0 text-ink-2" />
            <span className="min-w-0 flex-1 truncate text-[14px] text-ink">{positionTitle}</span>
            <TextButton onClick={() => setSheetOpen(true)} className="shrink-0">
              重新选择
            </TextButton>
          </div>
          <p className="mt-1 pl-6 font-mono text-[12px] text-ink-2">{formatLngLat(lng, lat)}</p>
        </section>

        {/* 3. 描述 */}
        <section className="card p-4">
          <TextArea
            label="描述"
            required
            maxLength={500}
            value={desc}
            onChange={(e) => setDesc(e.target.value)}
            placeholder="描述现场情况"
          />
        </section>

        {/* 4. 照片 */}
        <section className="card p-4">
          <div className="flex items-baseline">
            <h3 className="text-[13px] font-medium text-ink">照片</h3>
            <span className="ml-auto text-[12px] tabular-nums text-ink-2">
              {photos.length}/9
            </span>
          </div>
          <PhotoGrid
            className="mt-3"
            photos={photos}
            max={9}
            onAdd={() => albumRef.current?.click()}
            onRemove={(i) => setPhotos((list) => list.filter((_, idx) => idx !== i))}
          />
          <div className="mt-2.5 flex items-center gap-5">
            <TextButton
              onClick={() => cameraRef.current?.click()}
              className="inline-flex items-center gap-1"
            >
              <Plus size={13} strokeWidth={2.2} />
              拍照
            </TextButton>
            <TextButton
              onClick={() => albumRef.current?.click()}
              className="inline-flex items-center gap-1"
            >
              <ImagePlus size={13} strokeWidth={2} />
              从相册选择
            </TextButton>
            {uploading ? <span className="text-[11px] text-ink-2">上传中…</span> : null}
          </div>
          {/* 两个入口：capture 直接调相机，另一个走相册；选完即压缩上传 */}
          <input
            ref={cameraRef}
            type="file"
            accept="image/*"
            capture="environment"
            className="hidden"
            onChange={(e) => {
              void pickPhotos(e.target.files)
              e.target.value = ''
            }}
          />
          <input
            ref={albumRef}
            type="file"
            accept="image/*"
            multiple
            className="hidden"
            onChange={(e) => {
              void pickPhotos(e.target.files)
              e.target.value = ''
            }}
          />
        </section>

        {/* 5. 录音 */}
        <section className="card p-4">
          <h3 className="text-[13px] font-medium text-ink">录音</h3>
          <div className="mt-3">
            {recording ? (
              <button
                type="button"
                onClick={stopRecording}
                className="flex h-12 w-full items-center justify-center gap-1.5 rounded-control border border-alert/40 bg-alert/[0.06] text-[13px] text-alert"
              >
                <CircleStop size={15} strokeWidth={1.8} />
                停止录音 · {seconds}s
              </button>
            ) : audio ? (
              <AudioBar
                duration={audio.duration}
                src={audio.url}
                onDelete={() => setAudio(null)}
              />
            ) : (
              <button
                type="button"
                onClick={() => void startRecording()}
                className="flex h-12 w-full items-center justify-center gap-1.5 rounded-control border border-dashed border-ink-2/35 text-[13px] text-ink-2 transition-colors duration-240 hover:border-info/50 hover:text-info"
              >
                <Mic size={15} strokeWidth={1.8} />
                点击录音
              </button>
            )}
          </div>
          <p className="mt-2 text-[12px] leading-tight text-ink-2">最长 60 秒，超时自动停止</p>
        </section>
      </div>

      {/* 底部固定玻璃操作条 */}
      <div className="glass-bar fixed inset-x-0 bottom-0 z-30 flex items-center gap-3 border-t border-hairline px-4 pb-[calc(12px_+_env(safe-area-inset-bottom))] pt-3">
        <Button
          onClick={submit}
          disabled={!canSubmit}
          loading={submitting}
          className="ml-auto h-12 w-full rounded-[14px]"
        >
          提交标记
        </Button>
      </div>

      {/* 「重新选择」复用画板 4 的落点面板 */}
      <LandingPointSheet
        open={sheetOpen}
        lng={lng}
        lat={lat}
        onClose={() => setSheetOpen(false)}
        onChoose={handleLanding}
      />

      <Modal open={confirmOpen} onClose={() => setConfirmOpen(false)} width={320}>
        <div className="p-5">
          <h2 className="text-[16px] font-semibold text-ink">放弃本次编辑？</h2>
          <p className="mt-1.5 text-[13px] leading-relaxed text-ink-2">
            已填写的描述、照片和录音都不会保存。
          </p>
          <div className="mt-4 flex justify-end gap-2">
            <Button variant="secondary" size="sm" onClick={() => setConfirmOpen(false)}>
              继续编辑
            </Button>
            <Button
              variant="danger"
              size="sm"
              onClick={() => {
                setConfirmOpen(false)
                leave()
              }}
            >
              放弃
            </Button>
          </div>
        </div>
      </Modal>
    </MobileShell>
  )
}
