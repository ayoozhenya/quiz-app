
function $(id) {
    return document.getElementById(id);
}

function createOptionRow(data = {}) {
    const row = document.createElement("div");
    row.className = "option-row";

    row.innerHTML = `
        <input type="text" class="option-text" placeholder="Вариант ответа">
        <label class="inline-check">
            <input type="checkbox" class="option-correct">
            верный
        </label>
        <button type="button" class="btn btn-secondary btn-small remove-option">×</button>
    `;

    row.querySelector(".option-text").value = data.text || "";
    row.querySelector(".option-correct").checked = !!data.is_correct;

    row.querySelector(".remove-option").addEventListener("click", () => {
        const optionsContainer = row.parentElement;
        if (optionsContainer.querySelectorAll(".option-row").length <= 2) {
            alert("Вопрос должен содержать минимум 2 варианта");
            return;
        }
        row.remove();
        updateQuestionNumbers();
    });

    return row;
}

function createQuestionCard(data = {}) {
    const card = document.createElement("div");
    card.className = "question-card";

    card.innerHTML = `
        <div class="question-card-head">
            <h3 class="question-title">Вопрос</h3>
            <button type="button" class="btn btn-secondary btn-small remove-question">Удалить</button>
        </div>

        <div class="grid-2">
            <div>
                <label>Тип вопроса</label>
                <select class="question-type">
                    <option value="text">Текст</option>
                    <option value="image">Изображение</option>
                </select>
            </div>

            <div>
                <label class="inline-check">
                    <input type="checkbox" class="question-multiple">
                    Множественный выбор
                </label>
            </div>
        </div>

        <label>Текст вопроса</label>
        <textarea class="question-text" rows="3" placeholder="Введите текст вопроса"></textarea>

        <div class="image-block hidden">
            <label>Изображение вопроса</label>
            <input type="file" class="question-file" accept="image/*">
            <div class="image-preview-wrap hidden">
                <img class="question-preview" alt="preview">
            </div>
        </div>

        <div class="options-block">
            <div class="options-header">
                <h4>Варианты ответов</h4>
                <button type="button" class="btn btn-secondary btn-small add-option">+ Вариант</button>
            </div>
            <div class="options-container"></div>
        </div>
    `;

    const typeSelect = card.querySelector(".question-type");
    const multipleCheck = card.querySelector(".question-multiple");
    const textArea = card.querySelector(".question-text");
    const fileInput = card.querySelector(".question-file");
    const imageBlock = card.querySelector(".image-block");
    const previewWrap = card.querySelector(".image-preview-wrap");
    const preview = card.querySelector(".question-preview");
    const optionsContainer = card.querySelector(".options-container");

    typeSelect.value = data.question_type || "text";
    multipleCheck.checked = !!data.is_multiple;
    textArea.value = data.question_text || "";

    if (typeSelect.value === "image") {
        imageBlock.classList.remove("hidden");
    }

    if (data.image_data) {
        imageBlock.classList.remove("hidden");
        previewWrap.classList.remove("hidden");
        preview.src = data.image_data;
    }

    const initialOptions = data.options && data.options.length ? data.options : [
        { text: "", is_correct: false },
        { text: "", is_correct: false }
    ];

    initialOptions.forEach((opt) => {
        optionsContainer.appendChild(createOptionRow(opt));
    });

    typeSelect.addEventListener("change", () => {
        if (typeSelect.value === "image") {
            imageBlock.classList.remove("hidden");
        } else {
            imageBlock.classList.add("hidden");
        }
    });

    fileInput.addEventListener("change", async () => {
        const file = fileInput.files && fileInput.files[0];
        if (!file) {
            previewWrap.classList.add("hidden");
            preview.src = "";
            return;
        }
        const dataUrl = await readFileAsDataURL(file);
        preview.src = dataUrl;
        previewWrap.classList.remove("hidden");
        card.dataset.imageData = dataUrl;
    });

    card.querySelector(".add-option").addEventListener("click", () => {
        optionsContainer.appendChild(createOptionRow());
    });

    card.querySelector(".remove-question").addEventListener("click", () => {
        const builder = $("questionsBuilder");
        if (builder.querySelectorAll(".question-card").length <= 1) {
            alert("Должен остаться хотя бы один вопрос");
            return;
        }
        card.remove();
        updateQuestionNumbers();
    });

    return card;
}

function readFileAsDataURL(file) {
    return new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(reader.result);
        reader.onerror = () => reject(new Error("Не удалось прочитать файл"));
        reader.readAsDataURL(file);
    });
}

function updateQuestionNumbers() {
    const cards = document.querySelectorAll(".question-card");
    cards.forEach((card, idx) => {
        const title = card.querySelector(".question-title");
        if (title) title.textContent = `Вопрос ${idx + 1}`;
    });
}

function renderCategories() {
    const list = $("categoryList");
    if (!list) return;

    const categories = window.EXISTING_CATEGORIES || [];
    if (!categories.length) {
        list.innerHTML = "<p class='muted'>Пока нет доступных категорий.</p>";
        return;
    }

    list.innerHTML = categories.map(cat => `
        <label class="category-chip">
            <input type="checkbox" class="existing-category" value="${cat.name}">
            <span>${cat.name}</span>
        </label>
    `).join("");
}

async function collectQuestionData(card) {
    const type = card.querySelector(".question-type").value;
    const text = card.querySelector(".question-text").value.trim();
    const isMultiple = card.querySelector(".question-multiple").checked;
    const optionsRows = card.querySelectorAll(".option-row");

    let imageData = null;
    if (type === "image") {
        const fileInput = card.querySelector(".question-file");
        const file = fileInput.files && fileInput.files[0];
        if (file) {
            imageData = await readFileAsDataURL(file);
        } else if (card.dataset.imageData) {
            imageData = card.dataset.imageData;
        }
    }

    const options = [];
    optionsRows.forEach((row) => {
        const textInput = row.querySelector(".option-text");
        const correctCheck = row.querySelector(".option-correct");

        const optText = textInput.value.trim();
        if (!optText) return;

        options.push({
            text: optText,
            is_correct: correctCheck.checked
        });
    });

    return {
        question_type: type,
        question_text: text,
        image_data: imageData,
        is_multiple: isMultiple,
        options: options
    };
}

async function saveQuiz() {
    const title = $("quizTitle").value.trim();
    const description = $("quizDescription").value.trim();
    const timePerQuestion = parseInt($("timePerQuestion").value, 10) || 20;

    if (!title) {
        alert("Введите название квиза");
        return;
    }

    const categories = [];
    document.querySelectorAll(".existing-category:checked").forEach((el) => {
        categories.push(el.value.trim());
    });

    const extra = ($("extraCategories").value || "")
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean);

    extra.forEach((c) => {
        if (!categories.includes(c)) categories.push(c);
    });

    const cards = document.querySelectorAll(".question-card");
    const questions = [];

    for (const card of cards) {
        const q = await collectQuestionData(card);

        if (!q.question_text) {
            alert("У каждого вопроса должен быть текст");
            return;
        }

        if (q.question_type === "image" && !q.image_data) {
            alert("Для вопроса с изображением нужно выбрать файл");
            return;
        }

        if (!q.options || q.options.length < 2) {
            alert("У каждого вопроса должно быть минимум 2 варианта ответа");
            return;
        }

        const correctCount = q.options.filter(opt => opt.is_correct).length;
        if (correctCount === 0) {
            alert("У каждого вопроса должен быть хотя бы один правильный ответ");
            return;
        }

        if (!q.is_multiple && correctCount > 1) {
            alert("Для вопроса с одиночным выбором должен быть только один правильный ответ");
            return;
        }

        questions.push(q);
    }

    const payload = {
        title,
        description,
        time_per_question: timePerQuestion,
        categories,
        questions
    };

    const res = await fetch("/api/quizzes", {
        method: "POST",
        headers: {
            "Content-Type": "application/json"
        },
        body: JSON.stringify(payload)
    });

    const data = await res.json();

    if (!res.ok) {
        alert(data.error || "Ошибка при сохранении");
        return;
    }

    window.location.href = data.redirect;
}

window.addQuestionCard = function addQuestionCard(data = {}) {
    const builder = $("questionsBuilder");
    if (!builder) return;
    builder.appendChild(createQuestionCard(data));
    updateQuestionNumbers();
};

window.saveQuiz = saveQuiz;

document.addEventListener("DOMContentLoaded", () => {
    renderCategories();
    const builder = $("questionsBuilder");
    if (builder && !builder.children.length) {
        addQuestionCard();
    }
    updateQuestionNumbers();
});
