<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import * as THREE from 'three'
import { t } from '@/i18n'

const props = defineProps({
  username: {
    type: String,
    default: '用户',
  },
  size: {
    type: Number,
    default: 220,
  },
  bubbleMessages: {
    type: Array,
    default: () => [
      t('需要帮助时，点击我打开 AI 助手。'),
    ],
  },
  interactive: {
    type: Boolean,
    default: true,
  },
  animated: {
    type: Boolean,
    default: true,
  },
})

const emit = defineEmits(['open-chat'])

const canvasRef = ref(null)
const sceneWrapRef = ref(null)
const bubbleVisible = ref(false)
const typedBubbleText = ref('')

let renderer
let scene
let camera
let root
let headGroup
let leftEye
let rightEye
let leftEyeSpark
let rightEyeSpark
let faceLight
let resizeObserver
let animationFrame = 0
let startedAt = 0
let bubbleTimer = 0
let bubbleDismissTimer = 0
let typingTimer = 0

const materials = []
const geometries = []

const hostStyle = computed(() => ({
  width: `${props.size}px`,
  '--npc-size': `${props.size}px`,
}))

const activeBubble = computed(() => props.bubbleMessages[0] || '')
const activeBubbleText = computed(() => {
  const item = activeBubble.value
  return typeof item === 'string' ? item : item?.bubble_text || ''
})

const sceneRole = computed(() => props.interactive ? 'button' : 'img')
const sceneTabIndex = computed(() => props.interactive ? 0 : -1)

function emitOpenChat() {
  if (!props.interactive) return
  emit('open-chat')
}

function clearTypingTimer() {
  if (typingTimer) {
    window.clearTimeout(typingTimer)
    typingTimer = 0
  }
}

function typeBubbleText(text = activeBubbleText.value) {
  clearTypingTimer()
  typedBubbleText.value = ''
  if (!text) return
  let cursor = 0
  const tick = () => {
    cursor += 1
    typedBubbleText.value = text.slice(0, cursor)
    if (cursor < text.length) {
      typingTimer = window.setTimeout(tick, 34)
    }
  }
  typingTimer = window.setTimeout(tick, 120)
}

function material(options, MaterialType = THREE.MeshStandardMaterial) {
  const item = new MaterialType(options)
  materials.push(item)
  return item
}

function geometry(item) {
  geometries.push(item)
  return item
}

function addMesh(parent, geometryItem, materialItem, position, scale = [1, 1, 1]) {
  const mesh = new THREE.Mesh(geometryItem, materialItem)
  mesh.position.set(...position)
  mesh.scale.set(...scale)
  mesh.castShadow = true
  mesh.receiveShadow = true
  parent.add(mesh)
  return mesh
}

function createNpc() {
  const frostedShell = material({
    color: '#f7fbff',
    roughness: 0.14,
    metalness: 0.03,
    clearcoat: 0.9,
    clearcoatRoughness: 0.16,
  }, THREE.MeshPhysicalMaterial)
  const innerGlow = material({
    color: '#9edcff',
    roughness: 0.28,
    metalness: 0.03,
  }, THREE.MeshPhysicalMaterial)
  const trimBlue = material({
    color: '#46c7ff',
    emissive: '#0f6de6',
    emissiveIntensity: 0.2,
    roughness: 0.2,
    metalness: 0.08,
  })
  const facePanel = material({
    color: '#07142a',
  }, THREE.MeshBasicMaterial)
  const glow = material({
    color: '#7ff4ff',
    emissive: '#28d8ff',
    emissiveIntensity: 0.92,
    roughness: 0.2,
    metalness: 0.08,
  })
  const earShell = material({
    color: '#f7fcff',
    transparent: true,
    opacity: 0.9,
    roughness: 0.18,
    metalness: 0.04,
    clearcoat: 0.75,
    clearcoatRoughness: 0.22,
  }, THREE.MeshPhysicalMaterial)

  root = new THREE.Group()
  scene.add(root)

  headGroup = new THREE.Group()
  root.add(headGroup)

  headGroup.position.set(0, 0.88, 0)
  addMesh(headGroup, geometry(new THREE.SphereGeometry(0.74, 88, 52)), frostedShell, [0, 0.13, 0], [0.98, 0.88, 0.92])
  addMesh(headGroup, geometry(new THREE.SphereGeometry(0.46, 56, 30)), innerGlow, [0.08, 0.02, 0.1], [0.72, 0.5, 0.6])
  const topCrestBase = addMesh(headGroup, geometry(new THREE.CapsuleGeometry(0.055, 0.28, 12, 30)), frostedShell, [0, 0.735, 0.17], [1, 0.58, 0.42])
  topCrestBase.name = 'npcTopCrestBase'
  topCrestBase.rotation.z = Math.PI / 2
  topCrestBase.rotation.x = -0.08
  const topStatusPill = addMesh(headGroup, geometry(new THREE.CapsuleGeometry(0.027, 0.18, 10, 26)), trimBlue, [0, 0.782, 0.2], [1, 0.58, 0.32])
  topStatusPill.name = 'npcTopStatusPill'
  topStatusPill.rotation.z = Math.PI / 2
  topStatusPill.rotation.x = -0.1

  addMesh(headGroup, geometry(new THREE.SphereGeometry(0.18, 36, 20)), trimBlue, [-0.62, 0.14, 0.08], [0.5, 0.76, 0.46])
  addMesh(headGroup, geometry(new THREE.SphereGeometry(0.18, 36, 20)), trimBlue, [0.62, 0.14, 0.08], [0.5, 0.76, 0.46])
  const leftAudioEar = addMesh(headGroup, geometry(new THREE.CylinderGeometry(0.17, 0.17, 0.1, 40)), earShell, [-0.72, 0.16, 0.08], [0.86, 0.86, 0.68])
  leftAudioEar.name = 'npcLeftAudioEar'
  leftAudioEar.rotation.z = Math.PI / 2
  const rightAudioEar = addMesh(headGroup, geometry(new THREE.CylinderGeometry(0.17, 0.17, 0.1, 40)), earShell, [0.72, 0.16, 0.08], [0.86, 0.86, 0.68])
  rightAudioEar.name = 'npcRightAudioEar'
  rightAudioEar.rotation.z = Math.PI / 2
  const leftEarCore = addMesh(headGroup, geometry(new THREE.CylinderGeometry(0.1, 0.1, 0.11, 36)), trimBlue, [-0.76, 0.18, 0.13], [0.72, 0.72, 0.5])
  leftEarCore.name = 'npcEarBlueCore'
  leftEarCore.rotation.z = Math.PI / 2
  const rightEarCore = addMesh(headGroup, geometry(new THREE.CylinderGeometry(0.1, 0.1, 0.11, 36)), trimBlue, [0.76, 0.18, 0.13], [0.72, 0.72, 0.5])
  rightEarCore.name = 'npcEarBlueCore'
  rightEarCore.rotation.z = Math.PI / 2

  const visorTrim = addMesh(headGroup, geometry(new THREE.CapsuleGeometry(0.25, 0.36, 20, 54)), trimBlue, [0, 0.21, 0.8], [1.3, 0.96, 0.085])
  visorTrim.rotation.z = Math.PI / 2
  visorTrim.rotation.x = -0.03
  const visor = addMesh(headGroup, geometry(new THREE.CapsuleGeometry(0.228, 0.36, 18, 52)), facePanel, [0, 0.21, 0.835], [1.24, 0.91, 0.105])
  visor.rotation.z = Math.PI / 2
  visor.rotation.x = -0.03
  leftEye = addMesh(headGroup, geometry(new THREE.CapsuleGeometry(0.055, 0.13, 10, 22)), glow, [-0.18, 0.21, 0.915], [0.82, 1.04, 0.62])
  rightEye = addMesh(headGroup, geometry(new THREE.CapsuleGeometry(0.055, 0.13, 10, 22)), glow, [0.18, 0.21, 0.915], [0.82, 1.04, 0.62])
  leftEyeSpark = addMesh(headGroup, geometry(new THREE.SphereGeometry(0.016, 12, 10)), material({ color: '#f9ffff', emissive: '#ffffff', emissiveIntensity: 1.8 }), [-0.17, 0.25, 0.945], [1, 1, 1])
  rightEyeSpark = addMesh(headGroup, geometry(new THREE.SphereGeometry(0.016, 12, 10)), material({ color: '#f9ffff', emissive: '#ffffff', emissiveIntensity: 1.8 }), [0.19, 0.25, 0.945], [1, 1, 1])

  faceLight = new THREE.PointLight('#a9f5ff', 1.05, 3.4)
  faceLight.position.set(0, 0.98, 1.25)
  root.add(faceLight)
}

function smoothstep(edge0, edge1, value) {
  const x = Math.min(Math.max((value - edge0) / (edge1 - edge0), 0), 1)
  return x * x * (3 - 2 * x)
}

function motionPhase(elapsed) {
  const timeline = [
    { name: 'wave', duration: 3.6 },
    { name: 'idle', duration: 2.0 },
    { name: 'nod', duration: 2.8 },
    { name: 'idle', duration: 2.2 },
    { name: 'think', duration: 3.2 },
    { name: 'idle', duration: 1.8 },
    { name: 'complete', duration: 3.0 },
    { name: 'idle', duration: 2.4 },
  ]
  const total = timeline.reduce((sum, item) => sum + item.duration, 0)
  let cursor = elapsed % total
  for (const item of timeline) {
    if (cursor <= item.duration) return { name: item.name, progress: cursor / item.duration }
    cursor -= item.duration
  }
  return { name: 'idle', progress: 0 }
}

function resize() {
  if (!renderer || !camera || !sceneWrapRef.value) return
  const rect = sceneWrapRef.value.getBoundingClientRect()
  const width = Math.max(1, Math.floor(rect.width))
  const height = Math.max(1, Math.floor(rect.height))
  renderer.setSize(width, height, false)
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2))
  camera.aspect = width / height
  camera.updateProjectionMatrix()
}

function animate(now) {
  const elapsed = (now - startedAt) / 1000
  const motion = motionPhase(elapsed)
  const ease = smoothstep(0.06, 0.94, motion.progress)
  const wave = Math.sin(motion.progress * Math.PI * 8)
  const nod = Math.sin(motion.progress * Math.PI * 4)
  const nodDown = Math.max(0, nod)
  const think = Math.sin(motion.progress * Math.PI * 2)
  const complete = Math.sin(motion.progress * Math.PI * 2)

  if (root) {
    root.position.y = Math.sin(elapsed * 1.25) * 0.035
    root.rotation.y = Math.sin(elapsed * 0.5) * 0.08
  }
  if (headGroup) {
    headGroup.rotation.x = motion.name === 'nod' ? -nodDown * 0.06 : Math.sin(elapsed * 0.9) * 0.018
    headGroup.rotation.z = motion.name === 'think' ? think * 0.08 : Math.sin(elapsed * 0.65) * 0.018
  }
  if (faceLight) {
    faceLight.intensity = 0.78 + Math.sin(elapsed * 2.2) * 0.14
  }
  if (leftEye && rightEye) {
    const eyePulse = motion.name === 'think' ? 0.78 + Math.abs(think) * 0.28 : 1
    leftEye.scale.set(1, eyePulse, 1)
    rightEye.scale.set(1, eyePulse, 1)
  }
  if (leftEyeSpark && rightEyeSpark) {
    const eyeSparkPulse = 0.88 + Math.abs(Math.sin(elapsed * 2.4)) * 0.12
    leftEyeSpark.scale.setScalar(eyeSparkPulse)
    rightEyeSpark.scale.setScalar(eyeSparkPulse)
  }
  renderer?.render(scene, camera)
  animationFrame = requestAnimationFrame(animate)
}

function initScene() {
  if (!canvasRef.value || !sceneWrapRef.value) return
  scene = new THREE.Scene()
  camera = new THREE.PerspectiveCamera(35, 1, 0.1, 100)
  camera.position.set(0, 0.78, 4.35)
  camera.lookAt(0, 0.78, 0)

  renderer = new THREE.WebGLRenderer({
    canvas: canvasRef.value,
    alpha: true,
    antialias: true,
    preserveDrawingBuffer: true,
  })
  renderer.outputColorSpace = THREE.SRGBColorSpace
  renderer.shadowMap.enabled = true
  renderer.shadowMap.type = THREE.PCFSoftShadowMap

  scene.add(new THREE.HemisphereLight('#fff7ed', '#dbeafe', 3.1))
  const key = new THREE.DirectionalLight('#fff7d6', 2.55)
  key.position.set(3.2, 4.2, 4)
  key.castShadow = true
  scene.add(key)
  const fill = new THREE.DirectionalLight('#bae6fd', 1.55)
  fill.position.set(-4, 1.5, 2)
  scene.add(fill)

  createNpc()
  resize()
  resizeObserver = new ResizeObserver(resize)
  resizeObserver.observe(sceneWrapRef.value)
  startedAt = performance.now()
  if (props.animated) {
    animationFrame = requestAnimationFrame(animate)
  } else {
    renderer?.render(scene, camera)
  }
}

function cleanup() {
  if (animationFrame) cancelAnimationFrame(animationFrame)
  resizeObserver?.disconnect()
  renderer?.dispose()
  materials.forEach((item) => item.dispose())
  geometries.forEach((item) => item.dispose())
}

onMounted(initScene)
onMounted(() => {
  if (!activeBubbleText.value || !props.interactive) return
  bubbleTimer = window.setTimeout(() => {
    bubbleVisible.value = true
    typeBubbleText()
    bubbleDismissTimer = window.setTimeout(() => {
      bubbleVisible.value = false
    }, 6200)
  }, 1200)
})
watch(activeBubbleText, () => {
  if (bubbleVisible.value) typeBubbleText()
})
onBeforeUnmount(() => {
  cleanup()
  if (bubbleTimer) window.clearTimeout(bubbleTimer)
  if (bubbleDismissTimer) window.clearTimeout(bubbleDismissTimer)
  clearTypingTimer()
})
</script>

<template>
  <aside
    class="platform-ai-npc"
    :style="hostStyle"
    :aria-label="$t('AI 引导助手')"
  >
    <button
      v-if="activeBubbleText && interactive"
      type="button"
      class="npc-bubble"
      :class="{ visible: bubbleVisible }"
      @pointerdown.stop
      @click="emitOpenChat"
    >
      <span class="npc-bubble-text">{{ typedBubbleText || activeBubbleText }}</span>
      <span class="npc-type-caret" aria-hidden="true" />
    </button>

    <div
      ref="sceneWrapRef"
      class="npc-scene"
      :role="sceneRole"
      :tabindex="sceneTabIndex"
      @click="emitOpenChat"
      @keydown.enter.prevent="emitOpenChat"
      @keydown.space.prevent="emitOpenChat"
    >
      <canvas
        ref="canvasRef"
        class="npc-canvas"
        :aria-label="$t('AI 引导助手 3D 形象')"
      />
    </div>
  </aside>
</template>

<style scoped>
.platform-ai-npc {
  position: relative;
  z-index: 1;
  display: block;
  pointer-events: auto;
  user-select: none;
  --npc-bubble-width: 232px;
  --npc-bubble-gap: 8px;
}

.npc-bubble {
  position: absolute;
  right: 0;
  bottom: calc(var(--npc-size) + var(--npc-bubble-gap));
  width: min(var(--npc-bubble-width), calc(100vw - 32px));
  padding: 14px 18px;
  border-width: 0;
  border-radius: 18px;
  background:
    linear-gradient(135deg, rgba(59, 130, 246, 0.08), rgba(255, 255, 255, 0) 42%),
    #ffffff;
  color: #1e293b;
  box-shadow: 0 18px 46px rgba(15, 23, 42, 0.18), 0 6px 18px rgba(37, 99, 235, 0.08), inset 0 0 0 2px rgba(30, 41, 59, 0.82);
  font-size: 14px;
  line-height: 1.55;
  text-align: left;
  cursor: pointer;
  opacity: 0;
  transform: translateY(8px) scale(0.96);
  transition: opacity 0.24s ease, transform 0.24s ease;
}

.npc-bubble::before {
  content: '';
  position: absolute;
  left: 18px;
  right: 18px;
  top: 1px;
  height: 1px;
  border-radius: 999px;
  background: linear-gradient(90deg, transparent, rgba(255, 255, 255, 0.92), transparent);
}

.npc-bubble-text {
  display: inline;
}

.npc-type-caret {
  display: inline-block;
  width: 2px;
  height: 14px;
  margin-left: 2px;
  border-radius: 999px;
  background: #0f172a;
  vertical-align: -2px;
  animation: npc-caret-blink 0.92s steps(2, start) infinite;
}

@keyframes npc-caret-blink {
  0%, 45% { opacity: 1; }
  46%, 100% { opacity: 0; }
}

.npc-bubble.visible {
  opacity: 1;
  transform: translateY(0) scale(1);
}

.npc-scene {
  position: relative;
  width: var(--npc-size);
  height: var(--npc-size);
  cursor: pointer;
  outline: none;
  background: transparent;
}

.npc-scene::after {
  content: '';
  position: absolute;
  inset: auto 32% 32px;
  height: 10px;
  border-radius: 999px;
  background: rgba(15, 23, 42, 0.025);
  filter: blur(8px);
}

.npc-canvas {
  position: relative;
  z-index: 1;
  display: block;
  width: 100%;
  height: 100%;
}

@media (max-width: 720px) {
  .platform-ai-npc {
    --npc-bubble-width: min(232px, calc(100vw - 142px));
  }

  .npc-bubble {
    bottom: calc(var(--npc-size) + var(--npc-bubble-gap));
    padding: 12px 15px;
  }

}
</style>
