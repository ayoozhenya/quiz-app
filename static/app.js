
const socket = io();

let currentQuestion = null;
let answered = false;
let countdownTimer = null;
let remainingSeconds = 0;

function $(id) {
    return document.getElementById(id);
}

function toast(msg) {
    alert(msg);
}

function joinRoomFromDashboard() {
    const input = $("joinRoomCode");
    const code = (input ? input.value : "").trim().toUpperCase();

    if (!code) {
        toast("Введите код комнаты");
        return;
    }

    window.location.href = `/play/${code}`;
}

async function startQuizById(quizId) {
    try {
        const res = await fetch(`/api/quizzes/${quizId}/start`, {
            method: "POST",
            headers: {
                "Content-Type": "application/json"
            }
        });

        const data = await res.json();
        if (!res.ok) {
            toast(data.error || "Не удалось запустить квиз");
            return;
        }

        window.location.href = `/play/${data.room_code}`;
    } catch (error) {
        toast("Ошибка запуска квиза");
    }
}

async function startQuizByRoom(roomCode) {
    try {
        const res = await fetch(`/api/rooms/${roomCode}/start`, {
            method: "POST",
            headers: {
                "Content-Type": "application/json"
            }
        });

        const data = await res.json();
        if (!res.ok) {
            toast(data.error || "Не удалось запустить квиз");
            return;
        }
    } catch (error) {
        toast("Ошибка запуска квиза");
    }
}

socket.on("connect", () => {
    if (window.ROOM_CODE) {
        socket.emit("join_room", { code: window.ROOM_CODE });
    }
});

socket.on("error", (msg) => {
    if (msg) toast(msg);
});

socket.on("joined", (data) => {
    const badge = $("statusBadge");
    if (badge && data && data.status) {
        badge.textContent = `Статус: ${data.status}`;
    }
});

socket.on("quiz_started", (data) => {
    const badge = $("statusBadge");
    if (badge) badge.textContent = "Статус: running";
    const statusText = $("statusText");
    if (statusText) {
        statusText.textContent = `Квиз запущен: ${data.title}`;
    }
});

socket.on("room_state", (payload) => {
    if (!payload) return;

    const badge = $("stateBadge");
    const statusText = $("statusText");
    if (badge) badge.textContent = `Статус: ${payload.status}`;
    if (statusText && payload.status === "waiting") {
        statusText.textContent = "Ожидание организатора...";
    }

    const counter = $("questionCounter");
    if (counter) {
        if (payload.total) {
            counter.textContent = `Вопрос ${Math.min(payload.current_index + (payload.question ? 1 : 0), payload.total)} / ${payload.total}`;
        } else {
            counter.textContent = "Вопрос —";
        }
    }

    if (payload.question) {
        renderQuestion(payload.question, payload.time_left || 0, payload.current_index + 1, payload.total);
    } else if (payload.status === "finished") {
        showFinishedState();
    }
});

socket.on("new_question", (data) => {
    if (!data) return;
    renderQuestion(data.question, data.time, data.index, data.total);
});

socket.on("scores", (scores) => {
    renderScores(scores);
});

socket.on("quiz_end", (data) => {
    clearCountdown();
    showFinishedState(data && data.winner ? data.winner : "—");
    renderScores(data && data.scores ? data.scores : {});
});

function renderQuestion(question, time, index, total) {
    currentQuestion = question;
    answered = false;
    remainingSeconds = Number(time) || 0;

    const q = $("question");
    if (q) {
        q.textContent = `Вопрос ${index}/${total}: ${question.question_text}`;
    }

    const counter = $("questionCounter");
    if (counter) counter.textContent = `Вопрос ${index} / ${total}`;

    const timer = $("timer");
    if (timer) timer.textContent = `Время: ${remainingSeconds}`;

    const statusText = $("statusText");
    if (statusText) statusText.textContent = "Ответьте до окончания таймера.";

    const imageWrap = $("imageWrap");
    const questionImage = $("questionImage");
    if (question.question_type === "image" && question.image_data) {
        if (questionImage) questionImage.src = question.image_data;
        if (imageWrap) imageWrap.classList.remove("hidden");
    } else {
        if (imageWrap) imageWrap.classList.add("hidden");
        if (questionImage) questionImage.src = "";
    }

    const options = $("options");
    if (!options) return;

    options.innerHTML = "";

    const inputType = question.is_multiple ? "checkbox" : "radio";
    const groupName = "answer_option";

    question.options.forEach((opt) => {
        const label = document.createElement("label");
        label.className = "option-card";

        const input = document.createElement("input");
        input.type = inputType;
        input.name = groupName;
        input.value = opt.id;
        input.dataset.optionId = opt.id;

        const span = document.createElement("span");
        span.textContent = opt.text;

        label.appendChild(input);
        label.appendChild(span);
        options.appendChild(label);
    });

    const submitBtn = $("submitBtn");
    if (submitBtn) {
        submitBtn.disabled = false;
        submitBtn.style.display = "inline-flex";
    }

    clearCountdown();

    if (remainingSeconds > 0) {
        countdownTimer = setInterval(() => {
            remainingSeconds -= 1;
            if (timer) {
                timer.textContent = remainingSeconds >= 0 ? `Время: ${remainingSeconds}` : "Время вышло";
            }
            if (remainingSeconds <= 0) {
                clearCountdown();
                lockAnswering("Время вышло");
            }
        }, 1000);
    }
}

function clearCountdown() {
    if (countdownTimer) {
        clearInterval(countdownTimer);
        countdownTimer = null;
    }
}

function lockAnswering(message) {
    answered = true;

    const inputs = document.querySelectorAll("#options input");
    inputs.forEach((input) => {
        input.disabled = true;
    });

    const submitBtn = $("submitBtn");
    if (submitBtn) submitBtn.disabled = true;

    const statusText = $("statusText");
    if (statusText && message) statusText.textContent = message;
}

function submitAnswer() {
    if (answered || !currentQuestion) return;

    const selected = Array.from(document.querySelectorAll("#options input:checked"))
        .map((input) => Number(input.value))
        .filter((value) => Number.isFinite(value));

    if (selected.length === 0) {
        toast("Выберите хотя бы один вариант");
        return;
    }

    socket.emit("answer", {
        code: window.ROOM_CODE,
        selected: selected
    });

    lockAnswering("Ответ отправлен");
}

function renderScores(scores) {
    const list = $("scores");
    if (!list) return;

    list.innerHTML = "";

    Object.entries(scores || {})
        .sort((a, b) => b[1] - a[1])
        .forEach(([username, score], index) => {
            const li = document.createElement("li");
            li.innerHTML = `<span>${index + 1}. ${username}</span><strong>${score}</strong>`;
            list.appendChild(li);
        });
}

function showFinishedState(winner) {
    clearCountdown();

    const q = $("question");
    if (q) q.textContent = "Квиз завершён";

    const timer = $("timer");
    if (timer) timer.textContent = winner && winner !== "—" ? `Победитель: ${winner}` : "Победитель не определён";

    const statusText = $("statusText");
    if (statusText) statusText.textContent = "Игра завершена.";

    const options = $("options");
    if (options) {
        options.innerHTML = "<p class='muted'>Ответы больше не принимаются</p>";
    }

    const submitBtn = $("submitBtn");
    if (submitBtn) submitBtn.style.display = "none";
}

window.joinRoomFromDashboard = joinRoomFromDashboard;
window.startQuizById = startQuizById;
window.startQuizByRoom = startQuizByRoom;
window.submitAnswer = submitAnswer;
