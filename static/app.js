const video = document.getElementById("video");
const videoStage = document.getElementById("videoStage");
const canvas = document.getElementById("overlay");
const context = canvas.getContext("2d");
const message = document.getElementById("message");
const sourceStatus = document.getElementById("sourceStatus");
const measurementRows = document.getElementById("measurementRows");
const cameraButton = document.getElementById("cameraButton");
const videoFile = document.getElementById("videoFile");
const playButton = document.getElementById("playButton");
const calibrateButton = document.getElementById("calibrateButton");
const scanShelfButton = document.getElementById("scanShelfButton");
const measureButton = document.getElementById("measureButton");

let cameraStream = null;
let fileUrl = null;
let mode = "idle";
let calibrated = false;
let calibrationPoints = [];
let dragStart = null;
let dragEnd = null;
let measurements = [];
let books = [];
let otherItems = [];
let displayedFrame = 0;
let animationFrame = null;
let sweepActive = false;
let activeSweepId = null;
let captureTimer = null;
let captureInFlight = false;
let recognition = null;

async function api(path, body, method = "POST") {
  const options = body === undefined
    ? {}
    : {
        method,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      };
  const response = await fetch(path, options);
  const data = await response.json();
  if (!response.ok) {
    throw new Error(data.error || "The request could not be completed.");
  }
  return data;
}

function showError(error) {
  message.textContent = error.message || String(error);
}

function speakAgent(text) {
  document.getElementById("agentSpeech").textContent = text;
  if ("speechSynthesis" in window && window.SpeechSynthesisUtterance) {
    window.speechSynthesis.cancel();
    window.speechSynthesis.speak(new window.SpeechSynthesisUtterance(text));
  }
}

function renderInventory(delta) {
  const list = document.getElementById("liveInventory");
  for (const item of delta) {
    const row = document.createElement("li");
    const visibleText = item.spine_text ? ` — visible spine text: ${item.spine_text}` : "";
    row.textContent = `${item.id}: ${item.category}${visibleText} (${item.status})`;
    list.append(row);
  }
}

async function sendUtterance(text) {
  if (!activeSweepId || !text.trim()) return;
  const result = await api(`/api/sweep/${encodeURIComponent(activeSweepId)}/utterance`, { text });
  if (result.correction.action === "unknown") {
    speakAgent("I could not apply that correction. Please try a shelf label, appraisal, or print correction.");
  } else {
    speakAgent("Correction noted.");
    if (result.current_shelf) document.getElementById("bookShelf").value = result.current_shelf;
  }
}

function setupSpeechRecognition() {
  const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  const button = document.getElementById("voiceButton");
  const status = document.getElementById("voiceStatus");
  if (!Recognition) {
    button.disabled = true;
    status.textContent = "Speech recognition is unavailable. Use the correction text field.";
    return;
  }
  recognition = new Recognition();
  recognition.continuous = true;
  recognition.interimResults = false;
  recognition.onresult = (event) => {
    const result = event.results[event.results.length - 1];
    if (!result.isFinal) return;
    const text = result[0].transcript.trim();
    document.getElementById("utteranceText").value = text;
    sendUtterance(text).catch(showError);
  };
  recognition.onerror = () => {
    status.textContent = "Voice input stopped; use the correction text field if needed.";
    button.textContent = "Start voice corrections";
  };
  recognition.onend = () => {
    if (button.dataset.listening === "true" && sweepActive) {
      try { recognition.start(); } catch (_error) { /* Browser may still be stopping. */ }
    } else {
      button.textContent = "Start voice corrections";
    }
  };
  button.disabled = true;
  status.textContent = "Voice input is available. You can also type a correction.";
  button.addEventListener("click", () => {
    if (button.dataset.listening === "true") {
      button.dataset.listening = "false";
      recognition.stop();
    } else {
      button.dataset.listening = "true";
      button.textContent = "Stop voice corrections";
      try { recognition.start(); } catch (error) { showError(error); }
    }
  });
}

function beginLiveCapture() {
  if (captureTimer) clearInterval(captureTimer);
  captureTimer = setInterval(async () => {
    if (!sweepActive || !activeSweepId || video.paused || !video.videoWidth || captureInFlight) return;
    captureInFlight = true;
    try {
      const scale = Math.min(1, 960 / video.videoWidth);
      const frameCanvas = document.createElement("canvas");
      frameCanvas.width = Math.round(video.videoWidth * scale);
      frameCanvas.height = Math.round(video.videoHeight * scale);
      frameCanvas.getContext("2d").drawImage(video, 0, 0, frameCanvas.width, frameCanvas.height);
      const result = await api(`/api/sweep/${encodeURIComponent(activeSweepId)}/frame`, {
        frame: displayedFrame,
        image: frameCanvas.toDataURL("image/jpeg", 0.72),
      });
      if (result.say) speakAgent(result.say);
      renderInventory(result.inventory_delta || []);
    } catch (error) {
      document.getElementById("agentSpeech").textContent = error.message;
    } finally {
      captureInFlight = false;
    }
  }, 2000);
}

setupSpeechRecognition();

function updateButtons() {
  const hasVideo = video.readyState >= HTMLMediaElement.HAVE_METADATA;
  calibrateButton.disabled = !hasVideo || !sweepActive;
  scanShelfButton.disabled = !hasVideo || !sweepActive;
  measureButton.disabled = !hasVideo || !calibrated || !sweepActive;
  document.getElementById("measureWallButton").disabled = !hasVideo || !sweepActive;
  playButton.disabled = !hasVideo;
  playButton.textContent = video.paused ? "Play" : "Pause";
}

function updateRows() {
  measurementRows.replaceChildren();
  if (measurements.length === 0) {
    const row = document.createElement("tr");
    const cell = document.createElement("td");
    cell.colSpan = 4;
    cell.className = "empty-row";
    cell.textContent = "No measurements yet.";
    row.append(cell);
    measurementRows.append(row);
    return;
  }
  for (const item of measurements) {
    const row = document.createElement("tr");
    for (const value of [
      item.number,
      item.frame,
      Number(item.width_cm).toFixed(2),
      Number(item.height_cm).toFixed(2),
    ]) {
      const cell = document.createElement("td");
      cell.textContent = value;
      row.append(cell);
    }
    measurementRows.append(row);
  }
}

function updateBookSelect() {
  const select = document.getElementById("bookSelect");
  const selected = select.value;
  select.replaceChildren();
  if (books.length === 0) {
    const option = document.createElement("option");
    option.value = "";
    option.textContent = "No measured books";
    select.append(option);
    return;
  }
  for (const book of books) {
    const option = document.createElement("option");
    option.value = book.id;
    option.textContent = `${book.id} — ${book.title || "Unidentified"}`;
    select.append(option);
  }
  if (books.some((book) => book.id === selected)) select.value = selected;
  loadSelectedBook();
}

function updateOtherItems() {
  const list = document.getElementById("otherItems");
  list.replaceChildren();
  for (const item of otherItems) {
    const row = document.createElement("p");
    row.textContent = `${item.id}: ${item.category} — ${item.description} (${item.status})`;
    list.append(row);
  }
}

function loadSelectedBook() {
  const book = books.find((item) => item.id === document.getElementById("bookSelect").value);
  if (!book) return;
  document.getElementById("bookTitle").value = book.title || "";
  document.getElementById("bookAuthor").value = book.author || "";
  document.getElementById("bookEdition").value = book.edition || "";
  document.getElementById("bookIsbn").value = book.isbn || "";
  document.getElementById("bookShelf").value = book.shelf || "";
  document.getElementById("bookNeedsAppraisal").checked = book.status === "needs_appraisal";
  document.getElementById("bookReplacement").value = book.replacement_cost?.amount || "";
  document.getElementById("bookReplacementSource").value = book.replacement_cost?.source || "";
  document.getElementById("bookReplacementUrl").value = book.replacement_cost?.url || "";
  document.getElementById("bookReplacementDate").value = book.replacement_cost?.retrieved_at || "";
  document.getElementById("bookUsed").value = book.used_value?.amount || "";
  document.getElementById("bookUsedSource").value = book.used_value?.source || "";
  document.getElementById("bookUsedUrl").value = book.used_value?.url || "";
  document.getElementById("bookUsedDate").value = book.used_value?.retrieved_at || "";
  document.getElementById("bookCondition").value = book.used_value?.condition_assumed || "";
}

async function saveCurrentFrame(box = null) {
  if (!video.videoWidth || !video.videoHeight) {
    throw new Error("No video frame is available to save as evidence.");
  }
  const scale = Math.min(1, 1280 / video.videoWidth);
  const frameCanvas = document.createElement("canvas");
  frameCanvas.width = Math.round(video.videoWidth * scale);
  frameCanvas.height = Math.round(video.videoHeight * scale);
  const frameContext = frameCanvas.getContext("2d");
  frameContext.drawImage(video, 0, 0, frameCanvas.width, frameCanvas.height);
  if (box) {
    frameContext.strokeStyle = "#24a148";
    frameContext.lineWidth = Math.max(3, frameCanvas.width / 400);
    frameContext.strokeRect(
      box[0] * scale,
      box[1] * scale,
      (box[2] - box[0]) * scale,
      (box[3] - box[1]) * scale,
    );
  }
  const result = await api("/api/evidence", {
    frame: displayedFrame,
    image: frameCanvas.toDataURL("image/jpeg", 0.82),
  });
  return result.frame_ref;
}

function drawOverlay() {
  if (!canvas.width || !canvas.height) return;
  context.clearRect(0, 0, canvas.width, canvas.height);
  context.lineWidth = Math.max(2, canvas.width / 600);
  context.font = `${Math.max(14, canvas.width / 70)}px system-ui`;

  for (const item of measurements) {
    const [x1, y1, x2, y2] = item.box;
    context.strokeStyle = "#24a148";
    context.fillStyle = "#24a148";
    context.strokeRect(x1, y1, x2 - x1, y2 - y1);
    context.fillText(
      `${item.number}: ${Number(item.width_cm).toFixed(1)} × ${Number(item.height_cm).toFixed(1)} cm`,
      x1,
      Math.max(y1 - 8, 18),
    );
  }

  if (mode === "calibrating" && calibrationPoints.length) {
    context.strokeStyle = "#ff9f0a";
    context.fillStyle = "#ff9f0a";
    context.beginPath();
    calibrationPoints.forEach(([x, y], index) => {
      if (index === 0) context.moveTo(x, y);
      else context.lineTo(x, y);
      context.beginPath();
      context.arc(x, y, Math.max(5, canvas.width / 180), 0, Math.PI * 2);
      context.fill();
      context.beginPath();
      calibrationPoints.slice(0, index + 1).forEach(([px, py], pointIndex) => {
        if (pointIndex === 0) context.moveTo(px, py);
        else context.lineTo(px, py);
      });
      context.stroke();
    });
  }

  if (mode === "measuring" && dragStart && dragEnd) {
    context.strokeStyle = "#1677ff";
    context.strokeRect(
      dragStart[0],
      dragStart[1],
      dragEnd[0] - dragStart[0],
      dragEnd[1] - dragStart[1],
    );
  }
}

function canvasPoint(event) {
  const bounds = canvas.getBoundingClientRect();
  return [
    (event.clientX - bounds.left) * canvas.width / bounds.width,
    (event.clientY - bounds.top) * canvas.height / bounds.height,
  ];
}

function setMode(nextMode) {
  mode = nextMode;
  canvas.classList.toggle("interactive", mode !== "idle");
  drawOverlay();
}

async function stopExistingSource() {
  if (cameraStream) {
    cameraStream.getTracks().forEach((track) => track.stop());
    cameraStream = null;
  }
  if (fileUrl) {
    URL.revokeObjectURL(fileUrl);
    fileUrl = null;
  }
  if (animationFrame) {
    cancelAnimationFrame(animationFrame);
    animationFrame = null;
  }
  video.pause();
  video.srcObject = null;
  video.removeAttribute("src");
  videoStage.classList.remove("has-video");
  video.load();
  setMode("idle");
  calibrated = false;
  try {
    await api("/api/reset", {});
  } catch (error) {
    showError(error);
  }
  updateButtons();
}

function startFrameCounter() {
  const tick = () => {
    if (!video.paused && video.readyState >= HTMLMediaElement.HAVE_CURRENT_DATA) {
      displayedFrame += 1;
      animationFrame = requestAnimationFrame(tick);
    } else {
      animationFrame = null;
    }
  };
  if (animationFrame) cancelAnimationFrame(animationFrame);
  animationFrame = requestAnimationFrame(tick);
}

async function startCamera() {
  if (!window.isSecureContext || !navigator.mediaDevices?.getUserMedia) {
    const help = "This page is not a secure context. Open http://localhost:5000 on this computer, or use a trusted HTTPS address for phone/LAN camera access.";
    message.textContent = help;
    sourceStatus.textContent = "Camera blocked: this LAN page is using HTTP.";
    return;
  }
  await stopExistingSource();
  try {
    cameraStream = await navigator.mediaDevices.getUserMedia({
      video: { facingMode: { exact: "environment" } },
      audio: false,
    });
    video.srcObject = cameraStream;
    await video.play();
    displayedFrame = 0;
    sourceStatus.textContent = "Back camera";
    message.textContent = "Back camera is live. Pause on the A4 sheet, then calibrate.";
    updateButtons();
    startFrameCounter();
  } catch (error) {
    const messages = {
      NotAllowedError: "Camera permission was denied. Allow camera access for this site in browser settings, then try again.",
      NotFoundError: "No available camera was found on this device.",
      OverconstrainedError: "The browser could not select a rear camera. Check that the device has a back camera and retry.",
      NotReadableError: "The camera is already in use or could not be opened. Close other camera apps and retry.",
      SecurityError: "The browser blocked camera access. Use localhost or a trusted HTTPS origin.",
    };
    const detail = messages[error.name] || "The browser could not open the camera. Check site permissions and retry.";
    message.textContent = detail;
    sourceStatus.textContent = "Could not open camera.";
  }
}

async function openVideoFile(file) {
  await stopExistingSource();
  fileUrl = URL.createObjectURL(file);
  video.src = fileUrl;
  video.load();
  try {
    await video.play();
    displayedFrame = 0;
    sourceStatus.textContent = file.name;
    message.textContent = "Pause on the A4 sheet, then calibrate.";
    updateButtons();
    startFrameCounter();
  } catch (error) {
    showError(error);
  }
}

function syncCanvasSize() {
  if (!video.videoWidth || !video.videoHeight) return;
  videoStage.classList.add("has-video");
  if (canvas.width !== video.videoWidth || canvas.height !== video.videoHeight) {
    canvas.width = video.videoWidth;
    canvas.height = video.videoHeight;
  }
  drawOverlay();
  updateButtons();
}

cameraButton.addEventListener("click", startCamera);
videoFile.addEventListener("change", (event) => {
  const file = event.target.files?.[0];
  if (file) openVideoFile(file);
});
playButton.addEventListener("click", async () => {
  if (video.paused) {
    try {
      await video.play();
      startFrameCounter();
    } catch (error) {
      showError(error);
    }
  } else {
    video.pause();
  }
  updateButtons();
});

scanShelfButton.addEventListener("click", async () => {
  if (!sweepActive || video.readyState < HTMLMediaElement.HAVE_CURRENT_DATA) return;
  const shelf = document.getElementById("bookShelf").value.trim();
  if (!shelf) {
    message.textContent = "Enter a shelf label in Review and identify books before scanning.";
    return;
  }
  video.pause();
  try {
    const frameRef = await saveCurrentFrame();
    const result = await api("/api/vision/frame", { frame_ref: frameRef, shelf });
    const latest = await api("/api/status");
    books = latest.books || [];
    updateBookSelect();
    message.textContent =
      `Shelf ${shelf}: detected ${result.detected}, added ${result.added}, skipped ${result.duplicates_skipped} duplicate spine(s).`;
  } catch (error) {
    showError(error);
  }
});

calibrateButton.addEventListener("click", () => {
  if (video.readyState < HTMLMediaElement.HAVE_METADATA) return;
  video.pause();
  updateButtons();
  calibrationPoints = [];
  setMode("calibrating");
  message.textContent = "Click the A4 corners clockwise: top-left, top-right, bottom-right, bottom-left.";
});

document.getElementById("identifyBookButton").addEventListener("click", async () => {
  const bookId = document.getElementById("bookSelect").value;
  if (!bookId) return;
  try {
    const result = await api(`/api/books/${encodeURIComponent(bookId)}/identify`, {});
    if (!result.identity) {
      message.textContent = result.reason;
      return;
    }
    books = books.map((book) => book.id === bookId ? result.identity : book);
    updateBookSelect();
    message.textContent = `Catalogue match: ${result.identity.title} (${result.identity.id_confidence.toFixed(2)} confidence). Verify before accepting.`;
  } catch (error) {
    showError(error);
  }
});

measureButton.addEventListener("click", () => {
  if (!sweepActive) {
    message.textContent = "Start a sweep and confirm country/currency before measuring.";
    return;
  }
  if (!calibrated) {
    message.textContent = "Calibrate the A4 sheet before measuring.";
    return;
  }
  video.pause();
  updateButtons();
  dragStart = null;
  dragEnd = null;
  setMode("measuring");
  message.textContent = "Drag a rectangle around one complete visible book spine.";
});

canvas.addEventListener("pointerdown", async (event) => {
  if (mode === "idle") return;
  event.preventDefault();
  const point = canvasPoint(event);
  if (mode === "calibrating") {
    calibrationPoints.push(point);
    drawOverlay();
    if (calibrationPoints.length === 4) {
      try {
        const result = await api("/api/calibrate", { corners: calibrationPoints });
        calibrated = result.calibrated;
        setMode("idle");
        message.textContent = "A4 calibrated. Select a complete spine to measure.";
      } catch (error) {
        calibrationPoints = [];
        drawOverlay();
        message.textContent = error.message;
      }
      updateRows();
      updateButtons();
    }
  } else if (mode === "measuring") {
    dragStart = point;
    dragEnd = point;
    canvas.setPointerCapture(event.pointerId);
    drawOverlay();
  }
});

canvas.addEventListener("pointermove", (event) => {
  if (mode !== "measuring" || !dragStart) return;
  dragEnd = canvasPoint(event);
  drawOverlay();
});

canvas.addEventListener("pointerup", async (event) => {
  if (mode !== "measuring" || !dragStart) return;
  dragEnd = canvasPoint(event);
  const box = [
    Math.min(dragStart[0], dragEnd[0]),
    Math.min(dragStart[1], dragEnd[1]),
    Math.max(dragStart[0], dragEnd[0]),
    Math.max(dragStart[1], dragEnd[1]),
  ];
  dragStart = null;
  dragEnd = null;
  setMode("idle");
  try {
    const frameRef = await saveCurrentFrame(box);
    const item = await api("/api/measure", {
      box,
      frame: displayedFrame,
      frame_ref: frameRef,
      shelf: document.getElementById("bookShelf").value.trim(),
      frame_width: video.videoWidth,
      frame_height: video.videoHeight,
    });
    measurements.push(item);
    const latest = await api("/api/status");
    books = latest.books;
    updateBookSelect();
    updateRows();
    message.textContent = `Spine ${item.number}: ${Number(item.width_cm).toFixed(1)} cm wide × ${Number(item.height_cm).toFixed(1)} cm high.`;
    drawOverlay();
  } catch (error) {
    showError(error);
  }
});

document.getElementById("clearButton").addEventListener("click", async () => {
  try {
    await api("/api/clear", {});
    measurements = [];
    books = [];
    updateRows();
    updateBookSelect();
    drawOverlay();
    message.textContent = "Measurements cleared.";
  } catch (error) {
    showError(error);
  }
});

document.getElementById("resetButton").addEventListener("click", async () => {
  try {
    await api("/api/reset", {});
    calibrated = false;
    setMode("idle");
    updateButtons();
    message.textContent = "Calibration reset; saved evidence and inventory were kept.";
  } catch (error) {
    showError(error);
  }
});

document.getElementById("startSweepButton").addEventListener("click", async () => {
  try {
    const result = await api("/api/sweep/start", {
      country: document.getElementById("country").value,
      currency: document.getElementById("currency").value,
      device: document.getElementById("deviceName").value,
    });
    sweepActive = true;
    activeSweepId = result.id;
    calibrated = false;
    measurements = [];
    books = [];
    otherItems = [];
    updateRows();
    updateBookSelect();
    updateOtherItems();
    document.getElementById("liveInventory").replaceChildren();
    document.getElementById("sendUtteranceButton").disabled = false;
    document.getElementById("setLiveShelfButton").disabled = false;
    document.getElementById("voiceButton").disabled = !recognition;
    document.getElementById("sweepStatus").textContent =
      `Sweep ${result.id} started at ${result.captured_at}.`;
    const country = document.getElementById("country").value.trim().toUpperCase();
    const currency = document.getElementById("currency").value.trim().toUpperCase();
    speakAgent(`Hello. I will help document the visible contents of your library for ${country}, using ${currency}. Keep items in place and move slowly; I will flag anything uncertain for review.`);
    message.textContent = "Sweep active. Show the A4 reference, pause, then calibrate.";
    if (!video.paused && video.readyState >= HTMLMediaElement.HAVE_CURRENT_DATA) beginLiveCapture();
    updateButtons();
  } catch (error) {
    showError(error);
  }
});

document.getElementById("sendUtteranceButton").addEventListener("click", async () => {
  const field = document.getElementById("utteranceText");
  try {
    await sendUtterance(field.value);
    field.value = "";
  } catch (error) {
    showError(error);
  }
});

document.getElementById("setLiveShelfButton").addEventListener("click", async () => {
  const label = document.getElementById("liveShelfLabel").value.trim();
  if (!label) return;
  try {
    await sendUtterance(`Now shelf ${label}`);
  } catch (error) {
    showError(error);
  }
});

document.getElementById("measureWallButton").addEventListener("click", async () => {
  if (!activeSweepId) return;
  try {
    const frameRef = await saveCurrentFrame();
    const payload = {
      frame_ref: frameRef,
      wall_id: document.getElementById("wallLabel").value.trim(),
      orientation: document.getElementById("wallOrientation").value,
      shelved: document.getElementById("wallShelved").checked,
      wall_corners: JSON.parse(document.getElementById("wallCorners").value),
    };
    const a4Text = document.getElementById("wallA4Corners").value.trim();
    if (a4Text) payload.a4_corners = JSON.parse(a4Text);
    const result = await api(`/api/sweep/${encodeURIComponent(activeSweepId)}/wall`, payload);
    const room = result.room;
    for (const [field, key] of [
      ["roomLength", "length_m"],
      ["roomWidth", "width_m"],
      ["roomHeight", "height_m"],
      ["shelvedArea", "shelved_wall_area_m2"],
    ]) {
      if (room[key] !== null && room[key] !== undefined) document.getElementById(field).value = room[key];
    }
    document.getElementById("wallStatus").textContent =
      `Wall saved (${result.wall.width_m.toFixed(2)} m × ${result.wall.height_m.toFixed(2)} m). ${result.review.join(" ")}`;
  } catch (error) {
    document.getElementById("wallStatus").textContent = error.message || String(error);
  }
});

document.getElementById("saveRoomButton").addEventListener("click", async () => {
  try {
    const result = await api("/api/sweep/room", {
      length_m: document.getElementById("roomLength").value,
      width_m: document.getElementById("roomWidth").value,
      height_m: document.getElementById("roomHeight").value,
      shelved_wall_area_m2: document.getElementById("shelvedArea").value,
    });
    message.textContent =
      `Room data saved: floor ${result.room.floor_area_m2} m² / ${result.room.floor_area_ft2} ft²; wall area ${result.room.wall_area_m2} m² / ${result.room.wall_area_ft2} ft².`;
  } catch (error) {
    showError(error);
  }
});

document.getElementById("bookSelect").addEventListener("change", loadSelectedBook);

document.getElementById("confirmBookButton").addEventListener("click", async () => {
  const bookId = document.getElementById("bookSelect").value;
  if (!bookId) return;
  try {
    const result = await api(`/api/books/${encodeURIComponent(bookId)}`, {
      title: document.getElementById("bookTitle").value,
      author: document.getElementById("bookAuthor").value,
      edition: document.getElementById("bookEdition").value,
      isbn: document.getElementById("bookIsbn").value,
      shelf: document.getElementById("bookShelf").value,
      identified: !document.getElementById("bookNeedsAppraisal").checked,
      needs_appraisal: document.getElementById("bookNeedsAppraisal").checked,
    }, "PATCH");
    books = books.map((book) => book.id === bookId ? result.book : book);
    updateBookSelect();
    message.textContent = "Identity saved as human-verified. Check the visible evidence before confirming.";
  } catch (error) {
    showError(error);
  }
});

document.getElementById("saveBookPriceButton").addEventListener("click", async () => {
  const bookId = document.getElementById("bookSelect").value;
  if (!bookId) return;
  try {
    const result = await api(`/api/books/${encodeURIComponent(bookId)}/valuation`, {
      replacement_cost: {
        amount: document.getElementById("bookReplacement").value,
        source: document.getElementById("bookReplacementSource").value,
        url: document.getElementById("bookReplacementUrl").value,
        retrieved_at: document.getElementById("bookReplacementDate").value,
      },
      used_value: {
        amount: document.getElementById("bookUsed").value,
        source: document.getElementById("bookUsedSource").value,
        url: document.getElementById("bookUsedUrl").value,
        retrieved_at: document.getElementById("bookUsedDate").value,
        condition_assumed: document.getElementById("bookCondition").value,
      },
    });
    books = books.map((book) => book.id === bookId ? result.book : book);
    message.textContent = "Sourced book prices saved.";
  } catch (error) {
    showError(error);
  }
});

document.getElementById("addItemButton").addEventListener("click", async () => {
  try {
    const frameRef = await saveCurrentFrame();
    const itemResult = await api("/api/items", {
      category: document.getElementById("itemCategory").value,
      description: document.getElementById("itemDescription").value,
      brand_model: document.getElementById("itemBrand").value,
      dimensions_cm: {
        w: document.getElementById("itemWidth").value || null,
        h: document.getElementById("itemHeight").value || null,
        d: document.getElementById("itemDepth").value || null,
      },
      frame_ref: frameRef,
      art_is_print: document.getElementById("artIsPrint").checked,
      replacement_cost: {
        low: document.getElementById("itemPriceLow").value,
        high: document.getElementById("itemPriceHigh").value,
        source: document.getElementById("itemPriceSource").value,
        url: document.getElementById("itemPriceUrl").value,
        retrieved_at: document.getElementById("itemPriceDate").value,
      },
    });
    const latest = await api("/api/status");
    otherItems = latest.items;
    updateOtherItems();
    message.textContent = `Added ${itemResult.item.category}.`;
  } catch (error) {
    showError(error);
  }
});

document.getElementById("downloadButton").addEventListener("click", () => {
  window.location.href = "/api/export";
});
document.getElementById("downloadPacketButton").addEventListener("click", () => {
  window.location.href = "/api/claim-packet";
});
document.getElementById("openReportButton").addEventListener("click", () => {
  window.open("/api/report", "_blank", "noopener");
});
document.getElementById("finishSweepButton").addEventListener("click", async () => {
  try {
    const result = await api("/end", {});
    sweepActive = false;
    if (captureTimer) clearInterval(captureTimer);
    captureTimer = null;
    if (recognition) {
      document.getElementById("voiceButton").dataset.listening = "false";
      recognition.stop();
    }
    document.getElementById("voiceButton").disabled = true;
    document.getElementById("sendUtteranceButton").disabled = true;
    document.getElementById("setLiveShelfButton").disabled = true;
    document.getElementById("packetStatus").textContent =
      `Packet and report saved. ${result.review_items} review item(s) need attention.`;
    message.textContent = "Sweep packet generated. Download the JSON or open the HTML report.";
  } catch (error) {
    showError(error);
  }
});

video.addEventListener("loadedmetadata", syncCanvasSize);
video.addEventListener("loadeddata", syncCanvasSize);
video.addEventListener("play", () => {
  updateButtons();
  startFrameCounter();
  if (sweepActive) beginLiveCapture();
});
video.addEventListener("pause", updateButtons);
video.addEventListener("ended", updateButtons);
window.addEventListener("resize", drawOverlay);

api("/api/status")
  .then((result) => {
    calibrated = result.calibrated;
    measurements = result.measurements;
    sweepActive = result.sweep_active;
    books = result.books || [];
    otherItems = result.items || [];
    if (result.sweep) {
      document.getElementById("country").value = result.sweep.country;
      document.getElementById("currency").value = result.sweep.currency;
      document.getElementById("deviceName").value = result.sweep.device;
      document.getElementById("sweepStatus").textContent = `Active sweep ${result.sweep.id}.`;
      if (result.sweep.room) {
        document.getElementById("roomLength").value = result.sweep.room.length_m || "";
        document.getElementById("roomWidth").value = result.sweep.room.width_m || "";
        document.getElementById("roomHeight").value = result.sweep.room.height_m || "";
        document.getElementById("shelvedArea").value = result.sweep.room.shelved_wall_area_m2 || 0;
      }
    }
    updateRows();
    updateBookSelect();
    updateOtherItems();
    updateButtons();
    drawOverlay();
  })
  .catch(showError);
