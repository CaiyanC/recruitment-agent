import { useEffect, useMemo, useRef, useState } from 'react'
import axios from 'axios'

const api = axios.create({ baseURL: '/api', timeout: 300000 })

const emptyJob = { jobTitle: '', jobDescription: '', requirementsText: '', structuredJson: '' }
const emptyCandidate = { id: null, name: '', resumeText: '', resumeJson: '' }
const fileAccept = '.pdf,.docx,.png,.jpg,.jpeg,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document,image/png,image/jpeg'
const documentAccept = '.pdf,.docx,.txt,.md,.png,.jpg,.jpeg,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document,text/plain,text/markdown,image/png,image/jpeg'

export default function App() {
  const [jobs, setJobs] = useState([])
  const [candidates, setCandidates] = useState([])
  const [applications, setApplications] = useState([])
  const [positionId, setPositionId] = useState(null)
  const [candidateIds, setCandidateIds] = useState([])
  const [messages, setMessages] = useState([])
  const [input, setInput] = useState('')
  const [loading, setLoading] = useState(false)
  const [uploadingResume, setUploadingResume] = useState(false)
  const [status, setStatus] = useState('')
  const [backgroundStatus, setBackgroundStatus] = useState('')
  const [resumeFile, setResumeFile] = useState(null)
  const [jobForm, setJobForm] = useState(emptyJob)
  const [editingJobId, setEditingJobId] = useState(null)
  const [jobModalOpen, setJobModalOpen] = useState(false)
  const [jobFormTab, setJobFormTab] = useState('manual')
  const [jobFile, setJobFile] = useState(null)
  const [jobUploading, setJobUploading] = useState(false)
  const [candidateForm, setCandidateForm] = useState(emptyCandidate)
  const [selectedReport, setSelectedReport] = useState(null)
  const [materialModalOpen, setMaterialModalOpen] = useState(false)
  const [materialContext, setMaterialContext] = useState(null)
  const [interviewMaterials, setInterviewMaterials] = useState([])
  const [materialFile, setMaterialFile] = useState(null)
  const [materialText, setMaterialText] = useState('')
  const [materialType, setMaterialType] = useState('interview_record')
  const [materialGroup, setMaterialGroup] = useState('默认材料组')
  const [materialLoading, setMaterialLoading] = useState(false)
  const [resumeText, setResumeText] = useState("")
  const [candidateModalOpen, setCandidateModalOpen] = useState(false)
  const [candidateFormTab, setCandidateFormTab] = useState("text")
  const messagesEnd = useRef(null)
  const workspaceRef = useRef(null)
  const reportStreamRef = useRef({ text: '', timer: null })
  const materialTargetRef = useRef(null)
  const activeStreamRef = useRef(null)
  const streamSeqRef = useRef(0)
  const [reportPaneWidth, setReportPaneWidth] = useState(null)

  const selectedJob = useMemo(() => jobs.find(j => j.id === positionId), [jobs, positionId])
  const selectedCandidates = useMemo(
    () => candidates.filter(c => candidateIds.includes(c.candidate_id)),
    [candidates, candidateIds],
  )
  const singleReportDisabledReason = getSingleReportDisabledReason(selectedJob, selectedCandidates, loading)
  const compareDisabledReason = getCompareDisabledReason(selectedJob, selectedCandidates, loading)
  const materialDisabledReason = getMaterialDisabledReason(selectedJob, selectedCandidates, loading)
  const workflowState = getWorkflowState({
    jobs,
    candidates,
    applications,
    selectedJob,
    selectedCandidates,
    loading,
    uploadingResume,
    backgroundStatus,
  })

  useEffect(() => { refreshAll() }, [])
  useEffect(() => { messagesEnd.current?.scrollIntoView({ behavior: 'smooth' }) }, [messages, loading])

  const refreshAll = async () => {
    const [jr, cr, ar] = await Promise.all([
      api.get('/jobs').catch(() => ({ data: { items: [] } })),
      api.get('/candidates').catch(() => ({ data: { items: [] } })),
      api.get('/applications').catch(() => ({ data: { items: [] } })),
    ])
    setJobs(jr.data.items || [])
    setCandidates(cr.data.items || [])
    setApplications(ar.data.items || [])
  }

  const clearActiveStream = (streamId = null) => {
    if (streamId && activeStreamRef.current?.streamId !== streamId) return
    if (activeStreamRef.current?.timeoutId) clearTimeout(activeStreamRef.current.timeoutId)
    activeStreamRef.current = null
  }

  const resetStreamTimeout = (streamId = null) => {
    const active = activeStreamRef.current
    if (!active) return
    if (streamId && active.streamId !== streamId) return
    if (active.timeoutId) clearTimeout(active.timeoutId)
    active.timeoutId = setTimeout(() => {
      active.controller.abort()
      system(active.timeoutMessage)
    }, 60000)
  }

  const stopActiveStream = (message = '已停止生成') => {
    if (activeStreamRef.current?.controller) activeStreamRef.current.controller.abort()
    clearActiveStream()
    flushDraftReport()
    setStatus('')
    setLoading(false)
    system(message)
  }

  const createStreamController = (timeoutMessage) => {
    const controller = new AbortController()
    const streamId = streamSeqRef.current + 1
    streamSeqRef.current = streamId
    activeStreamRef.current = { controller, timeoutId: null, timeoutMessage, streamId }
    resetStreamTimeout(streamId)
    return { controller, streamId }
  }

  const findLatestReportFor = (candidateId, positionId, reportType = null) => {
    let candidates = applications.filter(a => a.candidate_id === candidateId && a.position_id === positionId)
    if (reportType) candidates = candidates.filter(a => a.report_type === reportType)
    candidates.sort((a, b) => new Date(b.created_at) - new Date(a.created_at))
    return candidates[0] || null
  }


  const system = (content) => setMessages(prev => [...prev, { role: 'system', content }])
  const assistant = (content, extra = {}) => setMessages(prev => [...prev, { role: 'assistant', content, ...extra }])

  const handleStreamEvent = (parsed, handlers = {}) => {
    if (parsed.event === 'token') {
      resetStreamTimeout()
      if (handlers.onToken) handlers.onToken(parsed.data)
      else appendStreamingToken(parsed.data)
    }
    if (parsed.event === 'progress' || parsed.event === 'start') {
      resetStreamTimeout()
      setStatus(parsed.message)
    }
    if (parsed.event === 'content_done') {
      resetStreamTimeout()
      flushDraftReport()
      setStatus(parsed.message || 'AI 已完成生成，正在保存报告...')
      handlers.onContentDone?.()
    }
    if (parsed.event === 'error') handlers.onError?.(parsed.data)
    if (parsed.event === 'done') handlers.onDone?.(parsed.data)
  }

  const consumeSseLines = (lines, handlers = {}) => {
    for (const line of lines) {
      if (!line.startsWith('data: ')) continue
      handleStreamEvent(JSON.parse(line.slice(6)), handlers)
    }
  }

  const startDraftReport = ({ candidateId, positionId: targetPositionId, reportType }) => {
    const candidate = candidates.find(item => item.candidate_id === candidateId)
    const job = jobs.find(item => item.id === targetPositionId)
    reportStreamRef.current.text = ''
    if (reportStreamRef.current.timer) {
      clearTimeout(reportStreamRef.current.timer)
      reportStreamRef.current.timer = null
    }
    setSelectedReport({
      id: null,
      isDraft: true,
      candidate_id: candidateId,
      candidate_name: candidate?.candidate_name,
      position_id: targetPositionId,
      position_title: job?.job_title,
      match_score: '--',
      match_result_json: '{}',
      question_json: '[]',
      report_json: JSON.stringify({ full_report: '正在生成报告...' }),
      report_type: reportType,
      created_at: new Date().toISOString(),
    })
  }

  const appendDraftReportToken = (token) => {
    reportStreamRef.current.text += token
    if (reportStreamRef.current.timer) return
    reportStreamRef.current.timer = setTimeout(() => {
      const text = reportStreamRef.current.text
      reportStreamRef.current.timer = null
      setSelectedReport(prev => prev?.isDraft ? {
        ...prev,
        report_json: JSON.stringify({ full_report: text || '正在生成报告...' }),
      } : prev)
    }, 120)
  }

  const flushDraftReport = () => {
    if (reportStreamRef.current.timer) {
      clearTimeout(reportStreamRef.current.timer)
      reportStreamRef.current.timer = null
    }
    const text = reportStreamRef.current.text
    setSelectedReport(prev => prev?.isDraft ? {
      ...prev,
      report_json: JSON.stringify({ full_report: text || '正在生成报告...' }),
    } : prev)
  }

  const parseJsonField = (text, fallback = null) => {
    if (!text?.trim()) return fallback
    try { return JSON.parse(text) } catch { throw new Error('JSON 格式不正确') }
  }

  const saveJob = async () => {
    if (!jobForm.jobTitle.trim() || !jobForm.jobDescription.trim()) {
      system('请填写岗位名称和岗位描述')
      return
    }
    setLoading(true)
    try {
      const payload = {
        job_title: jobForm.jobTitle,
        job_description: jobForm.jobDescription,
        requirements_text: jobForm.requirementsText,
      }
      if (jobForm.structuredJson.trim()) payload.structured_json = parseJsonField(jobForm.structuredJson)

      const { data } = editingJobId
        ? await api.put(`/jobs/${editingJobId}`, payload)
        : await api.post('/jobs', payload)

      setPositionId(data.id)
      setJobForm(emptyJob)
      setEditingJobId(null)
      setJobModalOpen(false)
      system(`${editingJobId ? '岗位已更新' : '岗位已创建'}：${data.job_title}`)
      await refreshAll()
    } catch (e) {
      system('保存岗位失败：' + (e?.response?.data?.detail || e.message))
    } finally {
      setLoading(false)
    }
  }

  const editJob = (job) => {
    setEditingJobId(job.id)
    setJobForm({
      jobTitle: job.job_title || '',
      jobDescription: job.job_description || '',
      requirementsText: job.requirements_text || '',
      structuredJson: stringifyMaybeJson(job.structured_json),
    })
    setJobFormTab('manual')
    setJobModalOpen(true)
  }

  const uploadJobDocument = async () => {
    if (!jobFile) return
    setJobUploading(true)
    try {
      const form = new FormData()
      form.append('file', jobFile)
      const resp = await fetch('/api/jobs/upload', { method: 'POST', body: form })
      if (!resp.ok) throw Object.assign(new Error(), { response: { data: await resp.json().catch(() => ({})) } })
      const data = await resp.json()
      setJobForm(f => ({
        ...f,
        jobTitle: data.job_title || f.jobTitle,
        jobDescription: data.job_description || f.jobDescription,
        structuredJson: data.structured_json ? JSON.stringify(data.structured_json, null, 2) : f.structuredJson,
      }))
      setJobFormTab('manual')
      system('岗位文档已解析，已回填到岗位表单')
    } catch (e) {
      system('岗位文档解析失败：' + (e?.response?.data?.detail || e.message))
    } finally {
      setJobUploading(false)
    }
  }

  const deleteJob = async (id) => {
    await api.delete(`/jobs/${id}`).catch(() => {})
    if (positionId === id) setPositionId(null)
    await refreshAll()
    system(`岗位 #${id} 已删除`)
  }

  const uploadResume = async () => {
    if (!resumeFile) return
    setUploadingResume(true)
    setBackgroundStatus('正在后台解析单份简历')
    try {
      const form = new FormData()
      form.append('file', resumeFile)
      const resp = await fetch('/api/agent/upload-resume', { method: 'POST', body: form })
      if (!resp.ok) throw Object.assign(new Error(), { response: { data: await resp.json().catch(() => ({})) } })
      const data = await resp.json()
      setResumeFile(null)
      setCandidateIds(prev => [...new Set([...prev, data.candidate_id])])
      system('简历已上传：' + (data.name || '未命名') + ' | ID: ' + data.candidate_id)
      setCandidateModalOpen(false)
      await refreshAll()
    } catch (e) {
      system('上传失败：' + (e?.response?.data?.detail || e.message))
    } finally {
      setBackgroundStatus('')
      setUploadingResume(false)
    }
  }

  const uploadResumeText = async () => {
    if (!resumeText.trim()) return
    setUploadingResume(true)
    setBackgroundStatus('正在后台解析简历文本')
    try {
      const { data } = await api.post('/agent/upload-resume-text', { text: resumeText })
      setResumeText('')
      setCandidateIds(prev => [...new Set([...prev, data.candidate_id])])
      system('简历文本已解析：' + (data.name || '未命名') + ' | ID: ' + data.candidate_id)
      await refreshAll()
    } catch (e) {
      system('文本解析失败：' + (e?.response?.data?.detail || e.message))
    } finally {
      setBackgroundStatus('')
      setUploadingResume(false)
    }
  }

  const editCandidate = async (id) => {
    try {
      const { data } = await api.get(`/candidates/${id}`)
      setCandidateForm({
        id,
        name: data.candidate_name || '',
        resumeText: data.resume_text || '',
        resumeJson: stringifyMaybeJson(data.resume_json),
        interviewStatus: data.interview_status || '未面试',
      })
    } catch {
      system('获取候选人失败')
    }
  }

  const saveCandidate = async () => {
    if (!candidateForm.id) return
    setLoading(true)
    try {
      const payload = {
        name: candidateForm.name,
        resume_text: candidateForm.resumeText,
      }
      if (candidateForm.resumeJson.trim()) payload.resume_json = parseJsonField(candidateForm.resumeJson)
      if (candidateForm.interviewStatus) payload.interview_status = candidateForm.interviewStatus
      await api.put(`/candidates/${candidateForm.id}`, payload)
      setCandidateForm(emptyCandidate)
      await refreshAll()
      system('候选人画像已更新')
    } catch (e) {
      system('保存候选人失败：' + (e?.response?.data?.detail || e.message))
    } finally {
      setLoading(false)
    }
  }

  const deleteCandidate = async (id) => {
    await api.delete(`/candidates/${id}`).catch(() => {})
    setCandidateIds(prev => prev.filter(item => item !== id))
    await refreshAll()
    system(`候选人 #${id} 已删除`)
  }

  const toggleCandidate = (id) => {
    setCandidateIds(prev => prev.includes(id) ? prev.filter(item => item !== id) : [...prev, id])
  }

  const selectJob = (id) => {
    setPositionId(positionId === id ? null : id)
  }

  const updateCandidateStatus = async (candidateId, interviewStatus) => {
    try {
      await api.put(`/candidates/${candidateId}`, { interview_status: interviewStatus })
      await refreshAll()
      system(`候选人状态已更新为：${interviewStatus}`)
    } catch (e) {
      system('更新候选人状态失败：' + (e?.response?.data?.detail || e.message))
    }
  }

  const runStructuredAnalysis = async () => {
    const candidateId = candidateIds[0]
    if (!positionId || !candidateId) {
      system('请先选择 1 个岗位和 1 位候选人')
      return
    }
    if (candidateIds.length > 1) {
      system('生成单人报告前请只选择 1 位候选人；多位候选人请使用“多人对比排序”')
      return
    }
    setLoading(true)
    setStatus('正在生成分析报告')
    startDraftReport({ candidateId, positionId, reportType: 'resume_screening' })
    system('正在报告区生成初筛报告...')
    const { controller, streamId } = createStreamController('生成报告超时，已自动停止。可以刷新历史记录查看是否已保存。')
    try {
      const resp = await fetch(`/api/agent/quick-analysis-stream?candidate_id=${candidateId}&position_id=${positionId}`, { method: 'POST', signal: controller.signal })
      const reader = resp.body.getReader()
      const decoder = new TextDecoder()
      let buffer = ''
      let finalData = null
      while (true) {
        const { done, value } = await reader.read()
        if (done) break
        buffer += decoder.decode(value, { stream: true })
        const lines = buffer.split('\n\n')
        buffer = lines.pop() || ''
        consumeSseLines(lines, {
          onToken: appendDraftReportToken,
          onDone: data => { finalData = data },
          onContentDone: () => {
            clearActiveStream(streamId)
            setLoading(false)
            setStatus('后台保存报告中...')
          },
          onError: data => system('分析失败：' + data),
        })
      }
      if (buffer.trim()) {
        consumeSseLines([buffer.trim()], {
          onToken: appendDraftReportToken,
          onDone: data => { finalData = data },
          onContentDone: () => {
            clearActiveStream(streamId)
            setLoading(false)
            setStatus('后台保存报告中...')
          },
          onError: data => system('分析失败：' + data),
        })
      }
      clearActiveStream(streamId)
      flushDraftReport()
      if (finalData?.application_id && (!activeStreamRef.current || activeStreamRef.current.streamId === streamId)) {
        await openReport(finalData.application_id)
      } else if (!finalData?.application_id) {
        await refreshAll()
        const latest = findLatestReportFor(candidateId, positionId, 'resume_screening')
        if (latest) await openReport(latest.id)
      }
      await refreshAll()
    } catch (e) {
      flushDraftReport()
      if (e.name !== 'AbortError') system('分析失败：' + (e?.response?.data?.detail || e.message))
    } finally {
      clearActiveStream(streamId)
      if (!activeStreamRef.current || activeStreamRef.current.streamId === streamId) {
        setStatus('')
        setLoading(false)
      }
    }
  }

  const runComprehensiveAnalysis = async (target = {}) => {
    const candidateId = target.candidate_id || candidateIds[0]
    const targetPositionId = target.position_id || positionId
    if (!candidateId || !targetPositionId) {
      system('请先选择 1 个岗位和 1 位候选人')
      return
    }
    if (!target.candidate_id && candidateIds.length > 1) {
      system('生成综合报告前请只选择 1 位候选人；多位候选人请使用“多人对比排序”')
      return
    }
    const targetContext = getMaterialContextFor(candidateId, targetPositionId, target)
    try {
      const materials = await fetchInterviewMaterials(candidateId, targetPositionId)
      if (!materials.length) {
        system(`当前对象还没有面试材料：${targetContext.candidate_name || `候选人 ${candidateId}`} · ${targetContext.position_title || `岗位 ${targetPositionId}`}。请在弹窗里上传后再生成综合报告。`)
        await openMaterialModal(targetContext)
        return
      }
    } catch (e) {
      system('检查面试材料失败：' + (e?.response?.data?.detail || e.message))
      return
    }
    setLoading(true)
    setStatus('正在生成综合分析报告')
    startDraftReport({ candidateId, positionId: targetPositionId, reportType: 'interview_comprehensive' })
    system('正在报告区生成综合报告...')
    const { controller, streamId } = createStreamController('综合报告生成超时，已自动停止。可以刷新历史记录查看是否已保存。')
    try {
      const resp = await fetch(`/api/agent/comprehensive-analysis-stream?candidate_id=${candidateId}&position_id=${targetPositionId}`, { method: 'POST', signal: controller.signal })
      const reader = resp.body.getReader()
      const decoder = new TextDecoder()
      let buffer = ''
      let finalData = null
      while (true) {
        const { done, value } = await reader.read()
        if (done) break
        buffer += decoder.decode(value, { stream: true })
        const lines = buffer.split('\n\n')
        buffer = lines.pop() || ''
        consumeSseLines(lines, {
          onToken: appendDraftReportToken,
          onDone: data => { finalData = data },
          onContentDone: () => {
            clearActiveStream(streamId)
            setLoading(false)
            setStatus('后台保存报告中...')
          },
          onError: data => system('综合分析失败：' + data),
        })
      }
      if (buffer.trim()) {
        consumeSseLines([buffer.trim()], {
          onToken: appendDraftReportToken,
          onDone: data => { finalData = data },
          onContentDone: () => {
            clearActiveStream(streamId)
            setLoading(false)
            setStatus('后台保存报告中...')
          },
          onError: data => system('综合分析失败：' + data),
        })
      }
      clearActiveStream(streamId)
      flushDraftReport()
      if (finalData?.application_id && (!activeStreamRef.current || activeStreamRef.current.streamId === streamId)) {
        await openReport(finalData.application_id)
      } else if (!finalData?.application_id) {
        await refreshAll()
        const latest = findLatestReportFor(candidateId, targetPositionId, 'interview_comprehensive')
        if (latest) await openReport(latest.id)
      }
      await refreshAll()
    } catch (e) {
      flushDraftReport()
      if (e.name !== 'AbortError') system('综合分析失败：' + (e?.response?.data?.detail || e.message))
    } finally {
      clearActiveStream(streamId)
      if (!activeStreamRef.current || activeStreamRef.current.streamId === streamId) {
        setStatus('')
        setLoading(false)
      }
    }
  }

  const runCompareAnalysis = async () => {
    if (candidateIds.length < 2 || !positionId) {
      system('请至少选择 2 位候选人和 1 个岗位')
      return
    }
    setLoading(true)
    setStatus('正在生成候选人对比')
    setMessages(prev => [...prev, { role: 'assistant', content: '', streaming: true }])
    try {
      const resp = await fetch(`/api/agent/quick-analysis-compare?candidate_ids=${encodeURIComponent(candidateIds.join(','))}&position_id=${positionId}`, { method: 'POST' })
      const reader = resp.body.getReader()
      const decoder = new TextDecoder()
      let buffer = ''
      while (true) {
        const { done, value } = await reader.read()
        if (done) break
        buffer += decoder.decode(value, { stream: true })
        const lines = buffer.split('\n\n')
        buffer = lines.pop() || ''
        for (const line of lines) {
          if (!line.startsWith('data: ')) continue
          const parsed = JSON.parse(line.slice(6))
          if (parsed.event === 'token') appendStreamingToken(parsed.data)
          if (parsed.event === 'progress' || parsed.event === 'start') setStatus(parsed.message)
          if (parsed.event === 'error') system('对比失败：' + parsed.data)
        }
      }
      finishStreaming()
    } catch (e) {
      finishStreaming()
      system('对比中断：' + e.message)
    } finally {
      setStatus('')
      setLoading(false)
    }
  }

  const sendChat = async () => {
    const text = input.trim()
    if (!text || loading) return
    setInput('')
    setLoading(true)
    setMessages(prev => [...prev, { role: 'user', content: text }, { role: 'assistant', content: '', streaming: true }])
    try {
      const resp = await fetch('/api/agent/chat-stream', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          message: text,
          history: messages.filter(m => ['user', 'assistant'].includes(m.role)).slice(-16),
          candidate_id: candidateIds[0] || null,
          position_id: positionId,
          application_id: selectedReport?.id || null,
        }),
      })
      const reader = resp.body.getReader()
      const decoder = new TextDecoder()
      let buffer = ''
      while (true) {
        const { done, value } = await reader.read()
        if (done) break
        buffer += decoder.decode(value, { stream: true })
        const lines = buffer.split('\n\n')
        buffer = lines.pop() || ''
        for (const line of lines) {
          if (!line.startsWith('data: ')) continue
          const parsed = JSON.parse(line.slice(6))
          if (parsed.event === 'token') appendStreamingToken(parsed.data)
          if (parsed.event === 'error') system('错误：' + parsed.data)
        }
      }
      finishStreaming()
    } catch (e) {
      finishStreaming()
      system('连接中断：' + e.message)
    } finally {
      setLoading(false)
    }
  }

  const appendStreamingToken = (token) => {
    setMessages(prev => {
      const copy = [...prev]
      const idx = copy.findIndex(m => m.streaming)
      if (idx >= 0) copy[idx] = { ...copy[idx], content: copy[idx].content + token }
      return copy
    })
  }

  const finishStreaming = (score) => {
    setMessages(prev => {
      const copy = [...prev]
      const idx = copy.findIndex(m => m.streaming)
      if (idx >= 0) copy[idx] = { ...copy[idx], streaming: false, matchScore: score }
      return copy
    })
  }

  const openReport = async (applicationId) => {
    const { data } = await api.get(`/applications/${applicationId}`)
    setSelectedReport(data)
    setApplications(prev => {
      const summary = {
        id: data.id,
        candidate_id: data.candidate_id,
        candidate_name: data.candidate_name,
        position_id: data.position_id,
        position_title: data.position_title,
        match_score: data.match_score,
        status: data.status,
        report_type: data.report_type,
        created_at: data.created_at,
      }
      const hasSummary = prev.some(item => item.id === data.id)
      if (!hasSummary) return [summary, ...prev]
      return prev.map(item => item.id === data.id ? summary : item)
    })
    if (data.candidate_id) setCandidateIds([data.candidate_id])
    if (data.position_id) setPositionId(data.position_id)
    setMessages(messagesForReport(data))
    return data
  }

  const deleteApplication = async (applicationId) => {
    if (!window.confirm('确定删除这条分析记录吗？候选人和岗位不会被删除。')) return
    try {
      await api.delete(`/applications/${applicationId}`)
      if (selectedReport?.id === applicationId) {
        setSelectedReport(null)
        setMessages([])
      }
      await refreshAll()
      system(`分析记录 #${applicationId} 已删除`)
    } catch (e) {
      system('删除分析记录失败：' + (e?.response?.data?.detail || e.message))
    }
  }

  const getMaterialTarget = (context = materialContext) => {
    return {
      candidateId: context?.candidate_id || candidateIds[0],
      positionId: context?.position_id || positionId,
    }
  }

  const getMaterialContextFor = (candidateId, targetPositionId, fallback = {}) => {
    const candidate = candidates.find(item => item.candidate_id === candidateId)
    const job = jobs.find(item => item.id === targetPositionId)
    return {
      candidate_id: candidateId,
      candidate_name: fallback.candidate_name || candidate?.candidate_name,
      position_id: targetPositionId,
      position_title: fallback.position_title || job?.job_title,
    }
  }

  const fetchInterviewMaterials = async (candidateId, targetPositionId) => {
    const { data } = await api.get(`/agent/interview-materials?candidate_id=${candidateId}&position_id=${targetPositionId}`)
    return data.items || []
  }

  const loadInterviewMaterials = async (context = materialContext) => {
    const { candidateId, positionId: targetPositionId } = getMaterialTarget(context)
    if (!candidateId || !targetPositionId) {
      setInterviewMaterials([])
      return
    }
    setInterviewMaterials(await fetchInterviewMaterials(candidateId, targetPositionId))
  }

  const openMaterialModal = async (reportContext = null) => {
    const nextContext = reportContext?.candidate_id && reportContext?.position_id
      ? reportContext
      : selectedReport?.candidate_id && selectedReport?.position_id
        ? selectedReport
        : null
    const { candidateId, positionId: targetPositionId } = getMaterialTarget(nextContext)
    if (!candidateId || !targetPositionId) {
      system('请先从历史记录打开一条初筛报告，或选择候选人和岗位')
      return
    }
    const lockedContext = nextContext || getMaterialContextFor(candidateId, targetPositionId)
    setInterviewMaterials([])
    materialTargetRef.current = lockedContext
    setMaterialContext(lockedContext)
    setMaterialModalOpen(true)
    setMaterialLoading(true)
    try {
      await loadInterviewMaterials(lockedContext)
    } catch (e) {
      system('获取面试材料失败：' + (e?.response?.data?.detail || e.message))
    } finally {
      setMaterialLoading(false)
    }
  }

  const openCandidateMaterialModal = (candidate) => {
    const targetPositionId = selectedReport?.candidate_id === candidate.candidate_id
      ? selectedReport.position_id
      : candidate.position_id || positionId
    if (!targetPositionId) {
      system('请先选择岗位，再给这位候选人上传面试材料')
      return
    }
    const job = jobs.find(item => item.id === targetPositionId)
    openMaterialModal({
      candidate_id: candidate.candidate_id,
      candidate_name: candidate.candidate_name,
      position_id: targetPositionId,
      position_title: job?.job_title || candidate.position_title,
    })
  }

  const uploadInterviewMaterial = async () => {
    const lockedContext = materialTargetRef.current || materialContext
    const { candidateId, positionId: targetPositionId } = getMaterialTarget(lockedContext)
    if (!candidateId || !targetPositionId || (!materialFile && !materialText.trim())) return
    setMaterialLoading(true)
    try {
      const form = new FormData()
      if (materialFile) form.append('file', materialFile)
      if (materialText.trim()) form.append('text', materialText.trim())
      form.append('material_type', materialType)
      form.append('material_group', materialGroup.trim() || '默认材料组')
      await api.post(`/agent/interview-materials?candidate_id=${candidateId}&position_id=${targetPositionId}`, form)
      setMaterialFile(null)
      setMaterialText('')
      await updateCandidateStatus(candidateId, '已面试')
      await loadInterviewMaterials({ candidate_id: candidateId, position_id: targetPositionId })
      const targetContext = getMaterialContextFor(candidateId, targetPositionId, lockedContext || {})
      system(`面试材料已上传到：${targetContext.candidate_name || `候选人 ${candidateId}`} · ${targetContext.position_title || `岗位 ${targetPositionId}`}。现在可以生成综合报告。`)
    } catch (e) {
      system('上传面试材料失败：' + (e?.response?.data?.detail || e.message))
    } finally {
      setMaterialLoading(false)
    }
  }

  const deleteInterviewMaterial = async (materialId) => {
    setMaterialLoading(true)
    try {
      await api.delete(`/agent/interview-materials/${materialId}`)
      await loadInterviewMaterials(materialContext)
      system('面试材料已删除')
    } catch (e) {
      system('删除面试材料失败：' + (e?.response?.data?.detail || e.message))
    } finally {
      setMaterialLoading(false)
    }
  }

  const exportReport = (format) => {
    if (!selectedReport?.id) return
    window.location.href = `/api/applications/${selectedReport.id}/export?format=${format}`
  }

  const printReport = () => window.print()

  const startResizeWorkspace = (event) => {
    const workspace = workspaceRef.current
    if (!workspace) return
    const rect = workspace.getBoundingClientRect()
    const onMove = (moveEvent) => {
      const minReport = 420
      const minActivity = 320
      const next = Math.max(minReport, Math.min(moveEvent.clientX - rect.left, rect.width - minActivity))
      setReportPaneWidth(next)
    }
    const onUp = () => {
      window.removeEventListener('mousemove', onMove)
      window.removeEventListener('mouseup', onUp)
    }
    window.addEventListener('mousemove', onMove)
    window.addEventListener('mouseup', onUp)
  }

  return (
    <div className="app">
      <aside className="sidebar">
        <div className="sidebar-header">
          <h2>招聘 Agent</h2>
          <button className="btn-ghost" onClick={() => setMessages([])}>清空日志</button>
        </div>

        <div className="sidebar-guide">
          <strong>{workflowState.title}</strong>
          <span>{workflowState.description}</span>
        </div>

        <details className="sidebar-section sidebar-collapsible" open>
          <summary>
            <span>岗位</span>
            <em>{selectedJob?.job_title || `${jobs.length} 个岗位`}</em>
          </summary>
          <button className="btn-primary btn-full" onClick={() => { setEditingJobId(null); setJobForm(emptyJob); setJobModalOpen(true) }}>创建岗位</button>
          <div className="sidebar-list tall">
            {jobs.map(job => (
              <div key={job.id} className={`sidebar-item ${positionId === job.id ? 'active' : ''}`} onClick={() => selectJob(job.id)}>
                <strong>{job.job_title}</strong>
                <span className="sub">ID: {job.id}</span>
                <div className="item-actions">
                  <button className="btn-ghost btn-xs" onClick={e => { e.stopPropagation(); editJob(job) }}>编辑</button>
                  <button className="btn-ghost btn-xs btn-danger" onClick={e => { e.stopPropagation(); deleteJob(job.id) }}>删除</button>
                </div>
              </div>
            ))}
            {!jobs.length && <p className="muted">先创建岗位，或上传岗位文档自动解析。</p>}
          </div>
        </details>

        <details className="sidebar-section sidebar-collapsible" open>
          <summary>
            <span>候选人</span>
            <em>{selectedCandidates.length ? `已选 ${selectedCandidates.length} 位` : `${candidates.length} 位候选人`}</em>
          </summary>
          <button className="btn-primary btn-full" onClick={() => { setCandidateModalOpen(true) }}>创建候选人</button>
          {candidateForm.id && (
            <div className="job-create-form">
              <input placeholder="姓名" value={candidateForm.name} onChange={e => setCandidateForm(f => ({ ...f, name: e.target.value }))} />
              <select value={candidateForm.interviewStatus || '未面试'} onChange={e => setCandidateForm(f => ({ ...f, interviewStatus: e.target.value }))}>
                <option value="未面试">未面试</option>
                <option value="已面试">已面试</option>
              </select>
              <textarea placeholder="简历结构化 JSON" rows={5} value={candidateForm.resumeJson} onChange={e => setCandidateForm(f => ({ ...f, resumeJson: e.target.value }))} />
              <button className="btn-primary btn-full" disabled={loading} onClick={saveCandidate}>保存候选人画像</button>
              <button className="btn-ghost btn-full" onClick={() => setCandidateForm(emptyCandidate)}>取消</button>
            </div>
          )}
          <div className="sidebar-list tall">
            {candidates.map(candidate => (
              <div key={candidate.candidate_id} className={`sidebar-item ${candidateIds.includes(candidate.candidate_id) ? 'active' : ''}`} onClick={() => toggleCandidate(candidate.candidate_id)}>
                <strong>{candidate.candidate_name || '未命名'}</strong>
                <span className={`status-pill ${candidate.interview_status === '已面试' ? 'done' : ''}`}>{candidate.interview_status || '未面试'}</span>
                <span className="sub">{candidate.position_title || '未分析'} · {candidate.match_score ?? '--'} 分</span>
                <div className="item-actions">
                  <button className="btn-ghost btn-xs" onClick={e => { e.stopPropagation(); editCandidate(candidate.candidate_id) }}>编辑</button>
                  <button className="btn-ghost btn-xs" onClick={e => { e.stopPropagation(); openCandidateMaterialModal(candidate) }}>面试材料</button>
                  <button className="btn-ghost btn-xs" onClick={e => { e.stopPropagation(); updateCandidateStatus(candidate.candidate_id, candidate.interview_status === '已面试' ? '未面试' : '已面试') }}>
                    {candidate.interview_status === '已面试' ? '标记未面试' : '标记已面试'}
                  </button>
                  <button className="btn-ghost btn-xs btn-danger" onClick={e => { e.stopPropagation(); deleteCandidate(candidate.candidate_id) }}>删除</button>
                </div>
              </div>
            ))}
            {!candidates.length && <p className="muted">上传简历后，候选人会出现在这里。</p>}
          </div>
        </details>

        <section className="sidebar-section">
          <h3>生成操作</h3>
          <button className="btn-primary btn-full" onClick={runStructuredAnalysis} disabled={Boolean(singleReportDisabledReason)} title={singleReportDisabledReason || '生成当前候选人的初筛报告'}>生成初筛报告</button>
          <button className="btn-ghost btn-full" onClick={runComprehensiveAnalysis} disabled={Boolean(singleReportDisabledReason)} title={singleReportDisabledReason || '结合面试材料生成综合报告'}>生成综合报告</button>
          <button className="btn-ghost btn-full" onClick={runCompareAnalysis} disabled={Boolean(compareDisabledReason)} title={compareDisabledReason || '对当前岗位下多位候选人排序'}>多人对比排序</button>
          {(singleReportDisabledReason || compareDisabledReason) && <p className="action-note">{singleReportDisabledReason || compareDisabledReason}</p>}
        </section>
      </aside>

      <main className="chat">
        <header className="chat-header">
          <div className="chat-header-info">
            <h1>招聘分析工作台</h1>
            <span className="status">
              {selectedJob ? `岗位：${selectedJob.job_title}` : '未选择岗位'}
              {' · '}
              {selectedCandidates.length ? `候选人：${selectedCandidates.map(c => c.candidate_name || c.candidate_id).join('、')}` : '未选择候选人'}
            </span>
          </div>
          <div className="chat-header-actions">
            {(status || backgroundStatus) && <span className="badge badge-job">{status || backgroundStatus}</span>}
            {loading && <button className="btn-ghost btn-xs" onClick={() => stopActiveStream()}>停止生成</button>}
            {selectedReport && <span className="badge badge-candidate">报告 #{selectedReport.id}</span>}
          </div>
        </header>

        <div
          className="workspace"
          ref={workspaceRef}
          style={reportPaneWidth ? { gridTemplateColumns: `${reportPaneWidth}px 10px minmax(340px, 1fr)` } : undefined}
        >
          <section className="report-pane">
            <WorkflowGuide state={workflowState} />
            <ContextOverview job={selectedJob} candidates={selectedCandidates} />
            <section className="current-actions">
              <div className="current-action-context">
                <strong>{selectedJob ? selectedJob.job_title : '还未选择岗位'}</strong>
                <span>{selectedCandidates.length ? selectedCandidates.map(c => c.candidate_name || `候选人 ${c.candidate_id}`).join('、') : '还未选择候选人'}</span>
              </div>
              <button className="btn-primary btn-xs" onClick={runStructuredAnalysis} disabled={Boolean(singleReportDisabledReason)} title={singleReportDisabledReason || '生成当前候选人的初筛报告'}>生成初筛报告</button>
              <button className="btn-ghost btn-xs" onClick={() => openMaterialModal()} disabled={Boolean(materialDisabledReason)} title={materialDisabledReason || '上传当前候选人的面试材料'}>面试材料</button>
              <button className="btn-ghost btn-xs" onClick={runComprehensiveAnalysis} disabled={Boolean(singleReportDisabledReason)} title={singleReportDisabledReason || '结合面试材料生成综合报告'}>生成综合报告</button>
              <button className="btn-ghost btn-xs" onClick={runCompareAnalysis} disabled={Boolean(compareDisabledReason)} title={compareDisabledReason || '对当前岗位下多位候选人排序'}>多人对比</button>
            </section>
            <ReportList applications={applications} selectedId={selectedReport?.id} onOpen={openReport} onDelete={deleteApplication} onMaterial={openMaterialModal} onRefresh={refreshAll} />
            <ReportDetail report={selectedReport} onExport={exportReport} onPrint={printReport} onMaterial={openMaterialModal} />
          </section>
          <div className="pane-resizer" onMouseDown={startResizeWorkspace} title="拖动调整左右宽度" />

          <section className="activity-pane">
            <div className="assistant-panel-head">
              <div>
                <p className="eyebrow">Assistant</p>
                <h2>追问与操作日志</h2>
              </div>
              <span>{messages.length} 条</span>
            </div>
            <div className="messages compact">
              {messages.map((msg, index) => <MessageBubble key={index} message={msg} />)}
              {loading && <div className="bubble bubble-system"><span className="bubble-icon">&#9881;</span><p>{status || '处理中...'}</p></div>}
              <div ref={messagesEnd} />
            </div>

            <div className="input-area">
              <textarea
                value={input}
                onChange={e => setInput(e.target.value)}
                onKeyDown={e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); sendChat() } }}
                placeholder="追问报告、面试重点、风险判断..."
                rows={1}
                disabled={loading}
              />
              <button className="btn-send" onClick={sendChat} disabled={!input.trim() || loading}><SendIcon /></button>
            </div>
          </section>
        </div>
      </main>
      {candidateModalOpen && (
        <div className="modal-backdrop" onMouseDown={() => setCandidateModalOpen(false)}>
          <div className="modal" onMouseDown={e => e.stopPropagation()}>
            <div className="modal-head">
              <h2>创建候选人</h2>
              <button className="btn-ghost btn-xs" onClick={() => setCandidateModalOpen(false)}>关闭</button>
            </div>
            <div className="tabs">
              <button className={candidateFormTab === "text" ? "active" : ""} onClick={() => setCandidateFormTab("text")}>粘贴文本</button>
              <button className={candidateFormTab === "upload" ? "active" : ""} onClick={() => setCandidateFormTab("upload")}>上传简历文档</button>
            </div>
            {candidateFormTab === "upload" ? (
              <div className="job-create-form">
                <label className="file-upload">
                  <input type="file" accept={fileAccept} onChange={e => setResumeFile(e.target.files?.[0] || null)} />
                  <span>{resumeFile ? resumeFile.name : "选择简历文件（PDF/Word/图片）"}</span>
                </label>
                <button className="btn-primary btn-full" disabled={!resumeFile || uploadingResume} onClick={uploadResume}>
                  {uploadingResume ? "后台解析中" : "上传并解析"}
                </button>
              </div>
            ) : (
              <div className="job-create-form">
                <textarea
                  placeholder="粘贴简历全文..."
                  rows={10}
                  value={resumeText}
                  onChange={e => setResumeText(e.target.value)}
                  style={{width:"100%", resize:"vertical", marginBottom:"8px"}}
                />
                <button className="btn-primary btn-full" disabled={!resumeText.trim() || uploadingResume} onClick={uploadResumeText}>
                  {uploadingResume ? "后台解析中" : "粘贴并解析"}
                </button>
              </div>
            )}
          </div>
        </div>
      )}
      {jobModalOpen && (
        <div className="modal-backdrop" onMouseDown={() => setJobModalOpen(false)}>
          <div className="modal" onMouseDown={e => e.stopPropagation()}>
            <div className="modal-head">
              <h2>{editingJobId ? '编辑岗位' : '创建岗位'}</h2>
              <button className="btn-ghost btn-xs" onClick={() => setJobModalOpen(false)}>关闭</button>
            </div>
            <div className="tabs">
              <button className={jobFormTab === 'manual' ? 'active' : ''} onClick={() => setJobFormTab('manual')}>手动输入</button>
              <button className={jobFormTab === 'upload' ? 'active' : ''} onClick={() => setJobFormTab('upload')}>上传岗位文档</button>
            </div>
            {jobFormTab === 'upload' && (
              <div className="job-create-form">
                <label className="file-upload">
                  <input type="file" accept={fileAccept} onChange={e => setJobFile(e.target.files?.[0] || null)} />
                  <span>{jobFile ? jobFile.name : '选择岗位文档（PDF/Word/图片）'}</span>
                </label>
                <button className="btn-primary btn-full" disabled={!jobFile || jobUploading} onClick={uploadJobDocument}>{jobUploading ? '解析中' : '解析并回填'}</button>
              </div>
            )}
            <div className="job-create-form">
              <input placeholder="岗位名称" value={jobForm.jobTitle} onChange={e => setJobForm(f => ({ ...f, jobTitle: e.target.value }))} />
              <textarea placeholder="岗位描述" rows={6} value={jobForm.jobDescription} onChange={e => setJobForm(f => ({ ...f, jobDescription: e.target.value }))} />
              <textarea placeholder="岗位结构化 JSON，可选" rows={5} value={jobForm.structuredJson} onChange={e => setJobForm(f => ({ ...f, structuredJson: e.target.value }))} />
              <button className="btn-primary btn-full" disabled={loading} onClick={saveJob}>{editingJobId ? '保存岗位画像' : '创建岗位'}</button>
            </div>
          </div>
        </div>
      )}
      {materialModalOpen && (
        <div className="modal-backdrop" onMouseDown={() => setMaterialModalOpen(false)}>
          <div className="modal" onMouseDown={e => e.stopPropagation()}>
            <div className="modal-head">
              <h2>面试材料</h2>
              <button className="btn-ghost btn-xs" onClick={() => setMaterialModalOpen(false)}>关闭</button>
            </div>
            <div className="material-target">
              <span>本次上传归属</span>
              <strong>{materialContext?.candidate_name || `候选人 ${materialContext?.candidate_id || ''}`}</strong>
              <em>{materialContext?.position_title || `岗位 ${materialContext?.position_id || ''}`}</em>
            </div>
            <p className="material-help">
              请确认候选人和岗位无误后再上传。题目和回答请使用同一个材料组名称，例如“ALOCS达人作业”。
            </p>
            <select className="material-type-select" value={materialType} onChange={e => setMaterialType(e.target.value)}>
              <option value="interview_record">面试对话/转写记录</option>
              <option value="assignment_question">题目/作业要求</option>
              <option value="candidate_answer">候选人回答/作业答案</option>
              <option value="other">其他材料</option>
            </select>
            <input
              className="material-group-input"
              placeholder="材料组/任务名称，例如：ALOCS达人作业"
              value={materialGroup}
              onChange={e => setMaterialGroup(e.target.value)}
            />
            <label className="file-upload">
              <input type="file" accept={documentAccept} onChange={e => setMaterialFile(e.target.files?.[0] || null)} />
              <span>{materialFile ? materialFile.name : '选择面试记录/题目/答案文件（Word/PDF/TXT/图片）'}</span>
            </label>
            <textarea
              className="material-textarea"
              placeholder="也可以直接粘贴面试记录、题目或候选人回答..."
              rows={5}
              value={materialText}
              onChange={e => setMaterialText(e.target.value)}
            />
            <button className="btn-primary btn-full" disabled={(!materialFile && !materialText.trim()) || materialLoading} onClick={uploadInterviewMaterial}>{materialLoading ? '处理中' : '上传面试材料'}</button>
            <button className="btn-ghost btn-full" disabled={materialLoading || loading || !interviewMaterials.length} onClick={() => { setMaterialModalOpen(false); runComprehensiveAnalysis(materialContext) }}>生成综合报告</button>
            <div className="material-list">
              {interviewMaterials.map(item => (
                <div className="material-item" key={item.id}>
                  <strong>{item.filename}</strong>
                  <span>{item.material_group || '默认材料组'} · {materialTypeLabel(item.material_type)} · {formatDateTime(item.created_at)} · {item.file_type}</span>
                  <button className="btn-ghost btn-xs btn-danger" onClick={() => deleteInterviewMaterial(item.id)}>删除</button>
                </div>
              ))}
              {!interviewMaterials.length && <p className="muted-text">暂无面试材料</p>}
            </div>
          </div>
        </div>
      )}
    </div>
  )
}

function WorkflowGuide({ state }) {
  return (
    <section className={`workflow-guide ${state.done ? 'done' : ''}`}>
      <div>
        <p className="eyebrow">下一步</p>
        <h2>{state.title}</h2>
        <p>{state.description}</p>
      </div>
      <div className="workflow-steps">
        {state.steps.map(step => (
          <span className={step.done ? 'done' : step.active ? 'active' : ''} key={step.label}>{step.label}</span>
        ))}
      </div>
    </section>
  )
}

function ContextOverview({ job, candidates }) {
  const jobJson = safeJson(job?.structured_json) || {}
  const mustHave = jobJson.must_have_skills || []
  const niceHave = jobJson.nice_to_have_skills || []

  return (
    <section className="context-overview">
      <div className="context-card context-job">
        <div className="context-card-head">
          <p className="eyebrow">Current Job</p>
          <h2>{job?.job_title || '未选择岗位'}</h2>
        </div>
        <p>{job?.job_description || '先在左侧选择或创建岗位，再上传简历并生成分析报告。'}</p>
        {(mustHave.length > 0 || niceHave.length > 0) && (
          <div className="context-tags">
            <TagList title="必备" items={mustHave} tone="good" />
            <TagList title="加分" items={niceHave} tone="neutral" />
          </div>
        )}
      </div>

      <div className="context-card">
        <div className="context-card-head">
          <p className="eyebrow">Selected Candidates</p>
          <h2>{candidates.length ? `${candidates.length} 位候选人` : '未选择候选人'}</h2>
        </div>
        <div className="candidate-strip">
          {candidates.length ? candidates.slice(0, 4).map(candidate => (
            <div className="candidate-chip" key={candidate.candidate_id}>
              <strong>{candidate.candidate_name || '未命名'}</strong>
              <span>{candidate.position_title || '未分析'} · {candidate.match_score ?? '--'} 分</span>
            </div>
          )) : <p className="muted-text">选择候选人后，这里会显示当前分析对象和最近分数。</p>}
        </div>
      </div>
    </section>
  )
}

function ReportList({ applications, selectedId, onOpen, onDelete, onMaterial, onRefresh }) {
  return (
    <section className="report-list-wide">
      <div className="section-title-row">
        <div>
          <p className="eyebrow">History</p>
          <h2>历史记录 / 分析记录</h2>
        </div>
        <div className="section-actions">
          <span>{applications.length} 份</span>
          <button className="btn-ghost btn-xs" onClick={onRefresh}>刷新</button>
        </div>
      </div>
      <div className="report-scroll">
        {applications.map(item => (
          <div key={item.id} className={`report-card ${selectedId === item.id ? 'active' : ''}`} onClick={() => onOpen(item.id)}>
            <button className="report-delete btn-ghost btn-xs btn-danger" onClick={e => { e.stopPropagation(); onDelete(item.id) }}>删除</button>
            <button className="report-material btn-ghost btn-xs" onClick={e => { e.stopPropagation(); onMaterial(item) }}>面试材料</button>
            <span>{item.position_title || `岗位 ${item.position_id}`}</span>
            <strong>{item.candidate_name || `候选人 ${item.candidate_id}`}</strong>
            <small>{reportTypeLabel(item.report_type)}</small>
            <small>{formatDateTime(item.created_at)}</small>
            <b>{item.match_score} 分</b>
          </div>
        ))}
        {!applications.length && <div className="empty-inline">暂无分析记录，先生成一份结构化报告。</div>}
      </div>
    </section>
  )
}

function ReportDetail({ report, onExport, onPrint, onMaterial }) {
  if (!report) {
    return (
      <div className="empty-report">
        <h2>选择候选人和岗位后生成报告</h2>
        <p>报告会固定展示分数、技能命中、短板、风险和面试问题，聊天区只负责追问和解释。</p>
      </div>
    )
  }

  const match = safeJson(report.match_result_json) || {}
  const questions = safeJson(report.question_json) || []
  const reportJson = safeJson(report.report_json) || {}
  const fullReport = reportJson.full_report || match.full_report
  const dimensions = match.dimension_scores || {}
  const overlap = match.skill_overlap || {}
  const matchedSkills = overlap.matched_must_have || []
  const missingSkills = match.missing_must_have || overlap.missing_must_have || []
  const isDraft = Boolean(report.isDraft)

  return (
    <article className="report-detail">
      <div className="report-head">
        <div>
          <p className="eyebrow">{isDraft ? '生成中的报告' : `分析报告 #${report.id}`}</p>
          <h2>{report.candidate_name || '未命名候选人'} · {report.position_title || '未命名岗位'}</h2>
          <p className="report-time">{reportTypeLabel(report.report_type)} · 分析时间：{formatDateTime(report.created_at)}</p>
        </div>
        <div className="score-ring">{report.match_score}<span>/100</span></div>
      </div>

      <div className="report-actions">
        <button className="btn-primary btn-xs" disabled={isDraft} onClick={() => onMaterial(report)}>上传面试材料</button>
        <button className="btn-ghost btn-xs" disabled={isDraft} onClick={() => onExport('markdown')}>导出报告</button>
        <button className="btn-ghost btn-xs" disabled={isDraft} onClick={() => onExport('docx')}>导出 Word</button>
        <button className="btn-ghost btn-xs" disabled={isDraft} onClick={() => onExport('csv')}>导出表格</button>
        <button className="btn-ghost btn-xs" onClick={onPrint}>打印/PDF</button>
      </div>

      {fullReport ? (
        <div className="report-section markdown-report">{renderMarkdown(fullReport)}</div>
      ) : (
        <>
          <section className="report-section">
            <h3>结论</h3>
            <p>{match.recommendation || reportJson.recommendation || '暂无结论'}</p>
            <p className="muted-text">{match.summary || reportJson.summary || '暂无总结'}</p>
          </section>

          <section className="report-grid">
            {['skill', 'expertise', 'project', 'potential', 'stability'].map(key => (
              <div className="metric" key={key}>
                <span>{dimensionLabel(key)}</span>
                <strong>{dimensions[key] ?? '--'}/20</strong>
              </div>
            ))}
          </section>

          <section className="report-section">
            <h3>必备技能命中</h3>
            <TagList title="已命中" items={matchedSkills.slice(0, 8)} tone="good" />
            <TagList title="缺失" items={missingSkills.slice(0, 8)} tone="bad" />
            {(matchedSkills.length > 8 || missingSkills.length > 8) && (
              <details className="inline-detail">
                <summary>查看全部技能明细</summary>
                <TagList title="已命中" items={matchedSkills} tone="good" />
                <TagList title="缺失" items={missingSkills} tone="bad" />
              </details>
            )}
          </section>

          <section className="report-columns">
            <ListBlock title="优势" items={match.strengths} limit={3} />
            <ListBlock title="缺口" items={match.gaps} limit={4} />
            <ListBlock title="风险" items={match.risks} limit={3} />
          </section>

          <details className="report-section detail-block">
            <summary>面试问题</summary>
            {questions.length ? questions.map((q, index) => (
              <div className="question-item" key={index}>
                <p className="q-title">{index + 1}. {q.question}</p>
                <p className="q-meta">{q.focus || q.category || '考察点'} · {q.reason}</p>
                {q.reference_answer && <p className="q-answer">{q.reference_answer}</p>}
              </div>
            )) : <p className="muted-text">暂无面试问题</p>}
          </details>
        </>
      )}
    </article>
  )
}

function MessageBubble({ message }) {
  return (
    <div className={`bubble bubble-${message.role}`}>
      <div className="bubble-avatar">{message.role === 'user' ? '我' : message.role === 'system' ? '!' : 'AI'}</div>
      <div className="bubble-content">
        {message.matchScore != null && <div className="score-badge">匹配分数：{message.matchScore}</div>}
        {renderMarkdown(message.content || '')}
        {message.analysisData?.questions?.length > 0 && (
          <div className="analysis-questions">
            <h4>面试问题</h4>
            {message.analysisData.questions.map((q, i) => <p key={i}>{i + 1}. {q.question}</p>)}
          </div>
        )}
      </div>
    </div>
  )
}

function ListBlock({ title, items, limit = 4 }) {
  const visibleItems = items?.slice(0, limit) || []
  const hiddenItems = items?.slice(limit) || []
  return (
    <div className="report-section">
      <h3>{title}</h3>
      {visibleItems.length ? visibleItems.map((item, index) => <p key={index}>- {item}</p>) : <p className="muted-text">暂无</p>}
      {hiddenItems.length > 0 && (
        <details className="inline-detail">
          <summary>查看其余 {hiddenItems.length} 条</summary>
          {hiddenItems.map((item, index) => <p key={index}>- {item}</p>)}
        </details>
      )}
    </div>
  )
}

function TagList({ title, items, tone = 'neutral' }) {
  return (
    <div className="tag-row">
      <span>{title}</span>
      <div>
        {items?.length ? items.map(item => <b className={`tag ${tone}`} key={item}>{item}</b>) : <em>暂无</em>}
      </div>
    </div>
  )
}

function renderMarkdown(text) {
  if (!text) return null
  const lines = text.split('\n')
  const nodes = []

  for (let index = 0; index < lines.length; index += 1) {
    const line = lines[index]
    if (isMarkdownTableStart(lines, index)) {
      const tableLines = []
      while (index < lines.length && isTableLine(lines[index])) {
        tableLines.push(lines[index])
        index += 1
      }
      index -= 1
      nodes.push(<MarkdownTable key={index} lines={tableLines} />)
      continue
    }

    if (line.startsWith('### ')) {
      nodes.push(<h4 key={index}>{line.slice(4)}</h4>)
      continue
    }
    if (line.startsWith('## ')) {
      nodes.push(<h3 key={index}>{line.slice(3)}</h3>)
      continue
    }
    if (line.startsWith('# ')) {
      nodes.push(<h2 key={index}>{line.slice(2)}</h2>)
      continue
    }
    if (!line.trim()) nodes.push(<div key={index} style={{ height: 6 }} />)
    else nodes.push(<p key={index}>{inlineBold(line)}</p>)
  }

  return nodes
}

function MarkdownTable({ lines }) {
  const header = splitTableRow(lines[0])
  const rows = lines.slice(2).map(splitTableRow)
  return (
    <div className="markdown-table-wrap">
      <table className="markdown-table">
        <thead>
          <tr>{header.map((cell, index) => <th key={index}>{inlineBold(cell)}</th>)}</tr>
        </thead>
        <tbody>
          {rows.map((row, rowIndex) => (
            <tr key={rowIndex}>{row.map((cell, cellIndex) => <td key={cellIndex}>{inlineBold(cell)}</td>)}</tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function isMarkdownTableStart(lines, index) {
  return isTableLine(lines[index]) && index + 1 < lines.length && isTableSeparator(lines[index + 1])
}

function isTableLine(line) {
  return /^\s*\|.+\|\s*$/.test(line || '')
}

function isTableSeparator(line) {
  return /^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?\s*$/.test(line || '')
}

function splitTableRow(line) {
  return line.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map(cell => cell.trim())
}

function inlineBold(text) {
  const parts = text.split(/(\*\*[^*]+\*\*)/g)
  return parts.map((part, index) => part.startsWith('**') && part.endsWith('**') ? <strong key={index}>{part.slice(2, -2)}</strong> : part)
}

function safeJson(value) {
  if (!value) return null
  if (typeof value === 'object') return value
  try { return JSON.parse(value) } catch { return null }
}

function stringifyMaybeJson(value) {
  const parsed = safeJson(value)
  return parsed ? JSON.stringify(parsed, null, 2) : ''
}

function messagesForReport(report) {
  const storedMessages = report.chat_messages || []
  if (storedMessages.length) {
    return storedMessages.map(message => ({
      role: message.role,
      content: message.content,
      createdAt: message.created_at,
    }))
  }

  const match = safeJson(report.match_result_json) || {}
  const reportJson = safeJson(report.report_json) || {}
  const fullReport = reportJson.full_report || match.full_report
  if (fullReport) return [{ role: 'assistant', content: fullReport }]
  return []
}

function formatDateTime(value) {
  if (!value) return '时间未知'
  const normalizedValue = typeof value === 'string' && !/[zZ]|[+-]\d{2}:\d{2}$/.test(value)
    ? `${value}Z`
    : value
  const date = new Date(normalizedValue)
  if (Number.isNaN(date.getTime())) return '时间未知'
  return date.toLocaleString('zh-CN', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  })
}

function getSingleReportDisabledReason(job, candidates, loading) {
  if (loading) return '正在生成中，请稍等'
  if (!job && !candidates.length) return '先选择岗位和 1 位候选人'
  if (!job) return '先选择岗位'
  if (!candidates.length) return '先选择 1 位候选人'
  if (candidates.length > 1) return '单人报告只能选择 1 位候选人'
  return ''
}

function getCompareDisabledReason(job, candidates, loading) {
  if (loading) return '正在生成中，请稍等'
  if (!job) return '先选择岗位'
  if (candidates.length < 2) return '至少选择 2 位候选人'
  return ''
}

function getMaterialDisabledReason(job, candidates, loading) {
  if (loading) return '正在生成中，请稍等'
  if (!job) return '先选择岗位'
  if (!candidates.length) return '先选择 1 位候选人'
  if (candidates.length > 1) return '请从候选人列表点某一位的“面试材料”'
  return ''
}

function getWorkflowState({ jobs, candidates, applications, selectedJob, selectedCandidates, loading, uploadingResume, backgroundStatus }) {
  const hasJob = Boolean(selectedJob)
  const hasCandidate = selectedCandidates.length > 0
  const hasOneCandidate = selectedCandidates.length === 1
  const hasManyCandidates = selectedCandidates.length > 1
  const hasReport = applications.length > 0
  const steps = [
    { label: '岗位', done: jobs.length > 0, active: !jobs.length },
    { label: '简历', done: candidates.length > 0, active: jobs.length > 0 && !candidates.length },
    { label: '选择', done: hasJob && hasCandidate, active: jobs.length > 0 && candidates.length > 0 && (!hasJob || !hasCandidate) },
    { label: '报告', done: hasReport, active: hasJob && hasCandidate && !hasReport },
  ]

  if (loading) {
    return {
      title: '正在生成，请先不要切换选择',
      description: '报告会边生成边显示，完成后自动保存到历史记录。',
      steps,
    }
  }
  if (uploadingResume || backgroundStatus) {
    return {
      title: '正在解析简历',
      description: backgroundStatus || '解析完成后，候选人会自动出现在左侧列表。',
      steps,
    }
  }
  if (!jobs.length) {
    return {
      title: '先创建岗位',
      description: '可以手动填写岗位，也可以上传岗位文档让系统自动回填。',
      steps,
    }
  }
  if (!candidates.length) {
    return {
      title: '上传候选人简历',
      description: '上传后系统会解析候选人画像，再选择岗位生成初筛报告。',
      steps,
    }
  }
  if (!hasJob || !hasCandidate) {
    return {
      title: '选择本次分析对象',
      description: '左侧选择 1 个岗位和候选人。单人报告选 1 位，多人排序选 2 位以上。',
      steps,
    }
  }
  if (hasManyCandidates) {
    return {
      title: '可以进行多人对比排序',
      description: '当前选择了多位候选人，适合比较同一岗位下谁更优先。',
      steps,
    }
  }
  if (hasOneCandidate && !hasReport) {
    return {
      title: '生成初筛报告',
      description: '系统会输出分数、优势短板、风险点和面试问题。',
      steps,
    }
  }
  return {
    title: '继续补充面试材料或查看历史',
    description: '初筛后可给候选人上传面试记录、作业题目和答案，再生成综合报告。',
    steps,
    done: true,
  }
}

function formatAnalysisSummary(data) {
  const result = data.match_result || {}
  return [
    `**匹配分数**：${data.match_score}/100`,
    `**结论**：${result.recommendation || '暂无'}`,
    '',
    `**总结**：${result.summary || '暂无'}`,
    '',
    `**缺失必备技能**：${(result.missing_must_have || []).join('、') || '暂无'}`,
  ].join('\n')
}

function dimensionLabel(key) {
  return {
    skill: '技能匹配',
    expertise: '经验匹配',
    project: '项目质量',
    potential: '成长潜力',
    stability: '稳定性',
  }[key] || key
}

function scoreLabel(score) {
  if (score >= 90) return '强烈推荐'
  if (score >= 75) return '推荐进入下一轮'
  if (score >= 60) return '建议补充验证'
  return '暂不推荐'
}

function reportTypeLabel(type) {
  return type === 'interview_comprehensive' ? '综合报告' : '初筛报告'
}

function materialTypeLabel(type) {
  return {
    interview_record: '面试记录',
    assignment_question: '题目',
    candidate_answer: '候选人回答',
    other: '其他材料',
  }[type] || '面试材料'
}

function SendIcon() {
  return (
    <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <line x1="22" y1="2" x2="11" y2="13" />
      <polygon points="22 2 15 22 11 13 2 9 22 2" />
    </svg>
  )
}
