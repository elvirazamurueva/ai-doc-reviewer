/**
 * Веб-панель «ИИ-рецензент документов и технических заданий».
 *
 * Логика работы с данными полностью выполняется на сервере через API.
 * Пользовательский текст никогда не вставляется через innerHTML:
 * элементы строятся через document.createElement и textContent.
 * Ключи и секреты в браузерном коде отсутствуют: все обращения к ИИ
 * выполняет сервер.
 */

(function () {
    "use strict";

    // ------------------------------------------------------------------
    // Русские подписи
    // ------------------------------------------------------------------

    const STATUS_LABELS = {
        completed: "Завершено",
        needs_review: "Требует проверки",
        error: "Ошибка",
    };

    const STATUS_CLASSES = {
        completed: "badge--success",
        needs_review: "badge--warning",
        error: "badge--danger",
    };

    const SEVERITY_LABELS = { low: "Низкий", medium: "Средний", high: "Высокий" };
    const SEVERITY_CLASSES = { low: "badge--muted", medium: "badge--warning", high: "badge--danger" };
    const CONFIDENCE_LABELS = { high: "Высокая", medium: "Средняя", low: "Низкая" };
    const CONFIDENCE_CLASSES = { high: "badge--success", medium: "badge--info", low: "badge--danger" };

    const REASON_LABELS = {
        LOW_CONFIDENCE: "Низкая уверенность модели",
        TOO_VAGUE_INPUT: "Неопределённый исходный текст",
        CONTRADICTORY_INPUT: "Противоречия в требованиях",
        INVALID_JSON: "Некорректный ответ модели",
        AI_API_ERROR: "Ошибка сервиса ИИ",
    };

    const ERROR_MESSAGES = {
        AI_API_ERROR:
            "Анализ не выполнен из-за технической ошибки сервиса ИИ. Результат требует ручной проверки.",
        INVALID_JSON:
            "Модель вернула ответ в некорректном формате. Результат требует ручной проверки.",
    };

    const DEFAULT_ERROR_MESSAGE = "Анализ не выполнен. Результат требует ручной проверки.";

    // ------------------------------------------------------------------
    // Элементы интерфейса
    // ------------------------------------------------------------------

    const elements = {
        topLoader: document.getElementById("top-loader"),
        navButtons: Array.from(document.querySelectorAll(".nav__btn")),
        sections: {
            documents: document.getElementById("section-documents"),
            analysis: document.getElementById("section-analysis"),
            reviews: document.getElementById("section-reviews"),
        },
        documentForm: document.getElementById("document-form"),
        documentTitle: document.getElementById("document-title"),
        documentText: document.getElementById("document-text"),
        charCounter: document.getElementById("char-counter"),
        charLimit: document.getElementById("char-limit"),
        createDocumentBtn: document.getElementById("create-document-btn"),
        refreshDocumentsBtn: document.getElementById("refresh-documents-btn"),
        documentsList: document.getElementById("documents-list"),
        analysisContainer: document.getElementById("analysis-container"),
        refreshReviewsBtn: document.getElementById("refresh-reviews-btn"),
        filterNeedsReview: document.getElementById("filter-needs-review"),
        filterDocument: document.getElementById("filter-document"),
        reviewsList: document.getElementById("reviews-list"),
        documentDialog: document.getElementById("document-dialog"),
        dialogTitle: document.getElementById("dialog-title"),
        dialogMeta: document.getElementById("dialog-meta"),
        dialogText: document.getElementById("dialog-text"),
        dialogClose: document.getElementById("dialog-close"),
        dialogCloseBtn: document.getElementById("dialog-close-btn"),
        dialogReviewBtn: document.getElementById("dialog-review-btn"),
        toasts: document.getElementById("toasts"),
    };

    // ------------------------------------------------------------------
    // Состояние
    // ------------------------------------------------------------------

    const state = {
        documents: [],
        reviews: [],
        maxTextLength: 30000,
        currentAnalysis: null, // { documentTitle, review }
        busyDocuments: new Set(), // защита от повторного запуска анализа
        creatingDocument: false,
        documentViewId: null,
    };

    // ------------------------------------------------------------------
    // Утилиты
    // ------------------------------------------------------------------

    function el(tag, options, children) {
        const node = document.createElement(tag);
        const opts = options || {};

        if (opts.className) {
            node.className = opts.className;
        }
        if (opts.text !== undefined && opts.text !== null) {
            node.textContent = String(opts.text);
        }
        if (opts.attrs) {
            Object.entries(opts.attrs).forEach(([key, value]) => {
                if (value !== undefined && value !== null) {
                    node.setAttribute(key, String(value));
                }
            });
        }
        if (opts.onClick) {
            node.addEventListener("click", opts.onClick);
        }
        if (children) {
            children.forEach((child) => {
                if (child) {
                    node.appendChild(child);
                }
            });
        }
        return node;
    }

    function formatDate(value) {
        if (!value) {
            return "—";
        }
        const date = new Date(value);
        if (Number.isNaN(date.getTime())) {
            return String(value);
        }
        return new Intl.DateTimeFormat("ru-RU", {
            day: "2-digit",
            month: "2-digit",
            year: "numeric",
            hour: "2-digit",
            minute: "2-digit",
        }).format(date);
    }

    function pluralize(count, forms) {
        const cases = [2, 0, 1, 1, 1, 1];
        const index = count % 100 > 4 && count % 100 < 20 ? 2 : cases[Math.min(count % 10, 5)];
        return forms[index];
    }

    function statusLabel(status) {
        return STATUS_LABELS[status] || "Неизвестный статус";
    }

    function statusClass(status) {
        return STATUS_CLASSES[status] || "badge--muted";
    }

    function reasonLabel(code) {
        return REASON_LABELS[code] || code;
    }

    function errorMessage(code) {
        return ERROR_MESSAGES[code] || DEFAULT_ERROR_MESSAGE;
    }

    function documentTitle(documentId) {
        const document = state.documents.find((item) => item.id === documentId);
        return document ? document.title : `Документ №${documentId}`;
    }

    function clearNode(node) {
        while (node.firstChild) {
            node.removeChild(node.firstChild);
        }
    }

    // ------------------------------------------------------------------
    // Уведомления и индикатор загрузки
    // ------------------------------------------------------------------

    function showToast(message, type) {
        const toast = el("div", {
            className: `toast toast--${type || "info"}`,
            text: message,
            attrs: { role: "status" },
        });
        elements.toasts.appendChild(toast);
        window.setTimeout(() => {
            if (toast.parentNode) {
                toast.parentNode.removeChild(toast);
            }
        }, 5000);
    }

    let activeRequests = 0;

    function setLoading(active) {
        activeRequests = Math.max(0, activeRequests + (active ? 1 : -1));
        elements.topLoader.classList.toggle("is-active", activeRequests > 0);
    }

    // ------------------------------------------------------------------
    // Обращение к API
    // ------------------------------------------------------------------

    class ApiError extends Error {
        constructor(message, status, code) {
            super(message);
            this.status = status;
            this.code = code || "HTTP_ERROR";
        }
    }

    async function apiRequest(url, options) {
        const settings = options || {};
        setLoading(true);
        try {
            const response = await fetch(url, {
                method: settings.method || "GET",
                headers: settings.body ? { "Content-Type": "application/json" } : undefined,
                body: settings.body ? JSON.stringify(settings.body) : undefined,
            });

            let data = null;
            const contentType = response.headers.get("content-type") || "";
            if (contentType.includes("application/json")) {
                data = await response.json();
            }

            if (!response.ok) {
                let detail = "Сервер вернул ошибку";
                if (data && typeof data.detail === "string" && data.detail) {
                    detail = data.detail;
                }
                throw new ApiError(detail, response.status, data && data.code);
            }
            return data;
        } catch (error) {
            if (error instanceof ApiError) {
                throw error;
            }
            throw new ApiError("Не удалось соединиться с сервером. Проверьте подключение.", 0, "NETWORK_ERROR");
        } finally {
            setLoading(false);
        }
    }

    // ------------------------------------------------------------------
    // Навигация
    // ------------------------------------------------------------------

    function switchSection(name) {
        elements.navButtons.forEach((button) => {
            button.classList.toggle("is-active", button.dataset.section === name);
        });
        Object.entries(elements.sections).forEach(([key, section]) => {
            section.classList.toggle("is-active", key === name);
        });
    }

    elements.navButtons.forEach((button) => {
        button.addEventListener("click", () => switchSection(button.dataset.section));
    });

    // ------------------------------------------------------------------
    // Раздел «Документы»
    // ------------------------------------------------------------------

    function renderDocuments() {
        clearNode(elements.documentsList);

        if (state.documents.length === 0) {
            elements.documentsList.appendChild(
                el("div", { className: "empty-state" }, [
                    el("p", { className: "empty-state__title", text: "Документов пока нет" }),
                    el("p", {
                        className: "empty-state__text",
                        text: "Добавьте техническое задание в форме выше, чтобы запустить ИИ-анализ.",
                    }),
                ])
            );
            return;
        }

        state.documents.forEach((document) => {
            const busy = state.busyDocuments.has(document.id);
            const reviewCount = state.reviews.filter((review) => review.document_id === document.id).length;

            const badges = el("div", { className: "badges" }, [
                el("span", {
                    className: "badge badge--info",
                    text:
                        reviewCount > 0
                            ? `${reviewCount} ${pluralize(reviewCount, ["рецензия", "рецензии", "рецензий"])}`
                            : "Без рецензий",
                }),
            ]);

            const reviewButton = el("button", {
                className: "btn btn--primary btn--small",
                text: busy ? "Анализ выполняется…" : "Запустить ИИ-анализ",
                attrs: { type: "button", "data-document-id": document.id },
                onClick: () => runAnalysis(document.id, document.title),
            });
            if (busy) {
                reviewButton.disabled = true;
            }

            const card = el(
                "article",
                { className: "item-card", attrs: { "data-document-id": document.id } },
                [
                    el("div", { className: "item-card__head" }, [
                        el("div", {}, [
                            el("h3", { className: "item-card__title", text: document.title }),
                            el("p", {
                                className: "item-card__meta",
                                text: `Создан: ${formatDate(document.created_at)}`,
                            }),
                        ]),
                        badges,
                    ]),
                    el("div", { className: "item-card__actions" }, [
                        el("button", {
                            className: "btn btn--ghost btn--small",
                            text: "Показать текст",
                            attrs: { type: "button" },
                            onClick: () => openDocumentDialog(document.id),
                        }),
                        reviewButton,
                    ]),
                ]
            );

            elements.documentsList.appendChild(card);
        });
    }

    async function loadDocuments() {
        try {
            const documents = await apiRequest("/documents?limit=100&offset=0");
            state.documents = Array.isArray(documents) ? documents : [];
            renderDocuments();
            renderDocumentFilter();
        } catch (error) {
            showToast(error.message, "error");
        }
    }

    async function createDocument(event) {
        event.preventDefault();

        if (state.creatingDocument) {
            return; // защита от повторной отправки формы
        }

        const title = elements.documentTitle.value.trim();
        const text = elements.documentText.value.trim();

        if (!title) {
            showToast("Укажите название документа.", "warning");
            elements.documentTitle.focus();
            return;
        }
        if (!text) {
            showToast("Введите текст технического задания.", "warning");
            elements.documentText.focus();
            return;
        }

        state.creatingDocument = true;
        elements.createDocumentBtn.disabled = true;
        elements.createDocumentBtn.textContent = "Сохранение…";

        try {
            const document = await apiRequest("/documents", {
                method: "POST",
                body: { title, text },
            });
            state.documents.unshift(document);
            renderDocuments();
            renderDocumentFilter();
            elements.documentForm.reset();
            updateCharCounter();
            showToast(`Документ «${document.title}» сохранён.`, "success");
            switchSection("documents");
        } catch (error) {
            showToast(`Не удалось сохранить документ: ${error.message}`, "error");
        } finally {
            state.creatingDocument = false;
            elements.createDocumentBtn.disabled = false;
            elements.createDocumentBtn.textContent = "Сохранить документ";
        }
    }

    function updateCharCounter() {
        const length = elements.documentText.value.length;
        elements.charCounter.textContent = `${length} ${pluralize(length, ["символ", "символа", "символов"])}`;
        elements.charLimit.textContent = `максимум ${state.maxTextLength}`;
        elements.charCounter.style.color = length > state.maxTextLength ? "var(--danger)" : "";
    }

    async function openDocumentDialog(documentId) {
        try {
            const document = await apiRequest(`/documents/${documentId}`);
            state.documentViewId = document.id;
            elements.dialogTitle.textContent = document.title;
            elements.dialogMeta.textContent = `Создан: ${formatDate(document.created_at)}`;
            elements.dialogText.textContent = document.text;
            if (typeof elements.documentDialog.showModal === "function") {
                elements.documentDialog.showModal();
            } else {
                elements.documentDialog.setAttribute("open", "");
            }
        } catch (error) {
            showToast(`Не удалось открыть документ: ${error.message}`, "error");
        }
    }

    function closeDocumentDialog() {
        if (typeof elements.documentDialog.close === "function") {
            elements.documentDialog.close();
        } else {
            elements.documentDialog.removeAttribute("open");
        }
    }

    // ------------------------------------------------------------------
    // Раздел «Просмотр рецензии»: подробный результат анализа
    // ------------------------------------------------------------------

    function renderAnalysisPlaceholder() {
        clearNode(elements.analysisContainer);
        elements.analysisContainer.appendChild(
            el("div", { className: "empty-state" }, [
                el("p", { className: "empty-state__title", text: "Рецензия ещё не открыта" }),
                el("p", {
                    className: "empty-state__text",
                    text: "Выберите документ в разделе «Документы» и запустите ИИ-анализ, либо откройте готовую рецензию в разделе «Рецензии».",
                }),
            ])
        );
    }

    function renderAnalysisLoading(title) {
        clearNode(elements.analysisContainer);
        elements.analysisContainer.appendChild(
            el("div", { className: "loading-block" }, [
                el("div", { className: "spinner", attrs: { "aria-hidden": "true" } }),
                el("p", {
                    text: `Анализируем документ «${title}». Это может занять несколько десятков секунд.`,
                }),
            ])
        );
    }

    function renderAnalysisError(message) {
        clearNode(elements.analysisContainer);
        elements.analysisContainer.appendChild(
            el("div", { className: "alert alert--danger" }, [
                el("p", { className: "alert__title", text: "Анализ не выполнен" }),
                el("p", { className: "alert__text", text: message }),
            ])
        );
    }

    function buildListBlock(title, items, emptyText) {
        const block = el("div", { className: "analysis-block" }, [el("h3", { text: title })]);
        const list = Array.isArray(items) ? items.filter(Boolean) : [];
        if (list.length === 0) {
            block.appendChild(el("p", { className: "item-card__meta", text: emptyText }));
            return block;
        }
        const ul = el("ul", { className: "analysis-list" });
        list.forEach((item) => ul.appendChild(el("li", { text: item })));
        block.appendChild(ul);
        return block;
    }

    function buildAnalysisView(title, review) {
        const result = review.review_json || {};
        const card = el("article", { className: "analysis-card" });

        // Шапка: статус, ручная проверка, уверенность модели
        const badges = el("div", { className: "badges" }, [
            el("span", { className: `badge ${statusClass(review.status)}`, text: statusLabel(review.status) }),
        ]);
        if (review.needs_review) {
            badges.appendChild(
                el("span", { className: "badge badge--warning", text: "Требует ручной проверки" })
            );
        }
        badges.appendChild(
            el("span", {
                className: `badge ${CONFIDENCE_CLASSES[result.confidence] || "badge--muted"}`,
                text: `Уверенность модели: ${CONFIDENCE_LABELS[result.confidence] || "—"}`,
            })
        );

        card.appendChild(
            el("div", { className: "analysis-card__header" }, [
                el("div", {}, [
                    el("h3", { className: "analysis-card__title", text: title }),
                    el("p", {
                        className: "item-card__meta",
                        text: `Рецензия №${review.id} · ${formatDate(review.created_at)}`,
                    }),
                ]),
                badges,
            ])
        );

        const body = el("div", { className: "analysis-card__body" });

        // Ошибка ИИ показывается как ошибка, а не как успешный анализ
        if (review.status === "error") {
            body.appendChild(
                el("div", { className: "alert alert--danger" }, [
                    el("p", { className: "alert__title", text: "Результат получен с ошибкой" }),
                    el("p", { className: "alert__text", text: errorMessage(review.error) }),
                ])
            );
        } else if (review.needs_review) {
            body.appendChild(
                el("div", { className: "alert alert--warning" }, [
                    el("p", { className: "alert__title", text: "Требуется ручная проверка" }),
                    el("p", {
                        className: "alert__text",
                        text: "Документ содержит неопределённости или противоречия. Результат носит рекомендательный характер.",
                    }),
                ])
            );
        }

        // Краткое резюме
        body.appendChild(
            el("div", { className: "analysis-block" }, [
                el("h3", { text: "Краткое резюме" }),
                el("p", { text: result.summary || "—" }),
            ])
        );

        // Риски
        const risksBlock = el("div", { className: "analysis-block" }, [el("h3", { text: "Выявленные риски" })]);
        const risks = Array.isArray(result.risks) ? result.risks : [];
        if (risks.length === 0) {
            risksBlock.appendChild(el("p", { className: "item-card__meta", text: "Риски не выявлены." }));
        } else {
            risks.forEach((risk) => {
                risksBlock.appendChild(
                    el("div", { className: "risk-item" }, [
                        el("span", {
                            className: `badge ${SEVERITY_CLASSES[risk.severity] || "badge--muted"}`,
                            text: SEVERITY_LABELS[risk.severity] || risk.severity,
                        }),
                        el("p", { className: "risk-item__text", text: risk.description || "—" }),
                    ])
                );
            });
        }
        body.appendChild(risksBlock);

        // Недостающие требования, вопросы, критерии приёмки
        body.appendChild(
            buildListBlock(
                "Недостающие требования",
                result.missing_requirements,
                "Недостающие требования не определены."
            )
        );
        body.appendChild(
            buildListBlock("Вопросы заказчику", result.questions_to_client, "Вопросы заказчику отсутствуют.")
        );
        body.appendChild(
            buildListBlock(
                "Критерии приёмки",
                result.acceptance_criteria,
                "Критерии приёмки не сформированы."
            )
        );

        // Причины ручной проверки
        if (Array.isArray(review.reason_codes) && review.reason_codes.length > 0) {
            body.appendChild(
                el("div", { className: "analysis-block" }, [
                    el("h3", { text: "Причины ручной проверки" }),
                    el(
                        "div",
                        { className: "reason-chips" },
                        review.reason_codes.map((code) =>
                            el("span", { className: "badge badge--warning", text: reasonLabel(code) })
                        )
                    ),
                ])
            );
        }

        card.appendChild(body);

        // Экспорт
        card.appendChild(
            el("div", { className: "analysis-card__footer" }, [
                el("span", { className: "item-card__meta", text: "Экспорт рецензии:" }),
                el("a", {
                    className: "btn btn--ghost btn--small",
                    text: "Скачать JSON",
                    attrs: {
                        href: `/reviews/${review.id}/export?format=json`,
                        download: `review_${review.id}.json`,
                    },
                }),
                el("a", {
                    className: "btn btn--ghost btn--small",
                    text: "Скачать CSV",
                    attrs: {
                        href: `/reviews/${review.id}/export?format=csv`,
                        download: `review_${review.id}.csv`,
                    },
                }),
            ])
        );

        return card;
    }

    function showAnalysis(review, title) {
        state.currentAnalysis = { documentTitle: title, review };
        clearNode(elements.analysisContainer);
        elements.analysisContainer.appendChild(buildAnalysisView(title, review));
        switchSection("analysis"); // раздел «Просмотр рецензии»
    }

    async function runAnalysis(documentId, title) {
        if (state.busyDocuments.has(documentId)) {
            return; // защита от повторного запуска при двойном нажатии
        }

        const hasPreviousReview = state.reviews.some((review) => review.document_id === documentId);
        if (hasPreviousReview) {
            const confirmed = window.confirm(
                `Для документа «${title}» уже есть рецензия. Запустить анализ повторно?`
            );
            if (!confirmed) {
                return;
            }
        }

        state.busyDocuments.add(documentId);
        renderDocuments();
        renderAnalysisLoading(title);
        switchSection("analysis");

        try {
            const review = await apiRequest(`/documents/${documentId}/review`, { method: "POST" });
            state.reviews.unshift(review);
            showAnalysis(review, title);
            renderDocuments();
            renderReviews();

            if (review.status === "error") {
                showToast(
                    "Анализ не выполнен: ошибка сервиса ИИ. Результат требует ручной проверки.",
                    "error"
                );
            } else if (review.needs_review) {
                showToast("Рецензия сформирована, требуется ручная проверка.", "warning");
            } else {
                showToast("Рецензия успешно сформирована.", "success");
            }
        } catch (error) {
            renderAnalysisError(
                error.status === 0
                    ? "Не удалось соединиться с сервером. Результат анализа не получен."
                    : "Не удалось выполнить анализ документа. Результат не получен."
            );
            showToast("Не удалось выполнить анализ документа.", "error");
        } finally {
            state.busyDocuments.delete(documentId);
            renderDocuments();
        }
    }

    // ------------------------------------------------------------------
    // Раздел «Рецензии»: список результатов
    // ------------------------------------------------------------------

    function renderDocumentFilter() {
        const select = elements.filterDocument;
        const selected = select.value;
        clearNode(select);
        select.appendChild(el("option", { text: "Все документы", attrs: { value: "" } }));
        state.documents.forEach((document) => {
            select.appendChild(el("option", { text: document.title, attrs: { value: String(document.id) } }));
        });
        if (selected && state.documents.some((document) => String(document.id) === selected)) {
            select.value = selected;
        }
    }

    function renderReviews() {
        clearNode(elements.reviewsList);

        if (state.reviews.length === 0) {
            elements.reviewsList.appendChild(
                el("div", { className: "empty-state" }, [
                    el("p", { className: "empty-state__title", text: "Рецензий пока нет" }),
                    el("p", {
                        className: "empty-state__text",
                        text: "Запустите ИИ-анализ документа, чтобы увидеть результат здесь.",
                    }),
                ])
            );
            return;
        }

        state.reviews.forEach((review) => {
            const badges = el("div", { className: "badges" }, [
                el("span", { className: `badge ${statusClass(review.status)}`, text: statusLabel(review.status) }),
            ]);
            if (review.needs_review) {
                badges.appendChild(
                    el("span", { className: "badge badge--warning", text: "Требует проверки" })
                );
            }
            if (review.error) {
                badges.appendChild(
                    el("span", { className: "badge badge--danger", text: reasonLabel(review.error) })
                );
            }

            const meta = el("div", {}, [
                el("h3", { className: "item-card__title", text: documentTitle(review.document_id) }),
                el("p", {
                    className: "item-card__meta",
                    text: `Рецензия №${review.id} · ${formatDate(review.created_at)}`,
                }),
            ]);

            const reasons = Array.isArray(review.reason_codes) ? review.reason_codes : [];
            if (reasons.length > 0) {
                const chips = el(
                    "div",
                    { className: "reason-chips" },
                    reasons.map((code) =>
                        el("span", { className: "badge badge--muted", text: reasonLabel(code) })
                    )
                );
                chips.style.marginTop = "8px";
                meta.appendChild(chips);
            }

            elements.reviewsList.appendChild(
                el("article", { className: "item-card", attrs: { "data-review-id": review.id } }, [
                    el("div", { className: "item-card__head" }, [meta, badges]),
                    el("div", { className: "item-card__actions" }, [
                        el("button", {
                            className: "btn btn--primary btn--small",
                            text: "Открыть результат",
                            attrs: { type: "button" },
                            onClick: () => openReview(review.id),
                        }),
                        el("a", {
                            className: "btn btn--ghost btn--small",
                            text: "Скачать JSON",
                            attrs: {
                                href: `/reviews/${review.id}/export?format=json`,
                                download: `review_${review.id}.json`,
                            },
                        }),
                        el("a", {
                            className: "btn btn--ghost btn--small",
                            text: "Скачать CSV",
                            attrs: {
                                href: `/reviews/${review.id}/export?format=csv`,
                                download: `review_${review.id}.csv`,
                            },
                        }),
                    ]),
                ])
            );
        });
    }

    async function loadReviews() {
        const params = new URLSearchParams({ limit: "100", offset: "0" });
        const needsReview = elements.filterNeedsReview.value;
        const documentId = elements.filterDocument.value;
        if (needsReview) {
            params.set("needs_review", needsReview);
        }
        if (documentId) {
            params.set("document_id", documentId);
        }

        try {
            const reviews = await apiRequest(`/reviews?${params.toString()}`);
            state.reviews = Array.isArray(reviews) ? reviews : [];
            renderReviews();
        } catch (error) {
            showToast(`Не удалось загрузить список рецензий: ${error.message}`, "error");
        }
    }

    async function openReview(reviewId) {
        try {
            const review = await apiRequest(`/reviews/${reviewId}`);
            showAnalysis(review, documentTitle(review.document_id));
        } catch (error) {
            showToast(`Не удалось открыть рецензию: ${error.message}`, "error");
        }
    }

    // ------------------------------------------------------------------
    // Инициализация
    // ------------------------------------------------------------------

    async function init() {
        renderAnalysisPlaceholder();
        renderReviews();

        try {
            const health = await apiRequest("/health");
            if (health && typeof health.max_text_length === "number") {
                state.maxTextLength = health.max_text_length;
            }
        } catch (error) {
            showToast("Сервер недоступен. Проверьте, запущено ли приложение.", "error");
        }

        updateCharCounter();
        await loadDocuments();
        await loadReviews();
    }

    // Обработчики событий
    elements.documentForm.addEventListener("submit", createDocument);
    elements.documentText.addEventListener("input", updateCharCounter);
    elements.refreshDocumentsBtn.addEventListener("click", loadDocuments);
    elements.refreshReviewsBtn.addEventListener("click", loadReviews);
    elements.filterNeedsReview.addEventListener("change", loadReviews);
    elements.filterDocument.addEventListener("change", loadReviews);
    elements.dialogClose.addEventListener("click", closeDocumentDialog);
    elements.dialogCloseBtn.addEventListener("click", closeDocumentDialog);
    elements.dialogReviewBtn.addEventListener("click", () => {
        const documentId = state.documentViewId;
        const document = state.documents.find((item) => item.id === documentId);
        closeDocumentDialog();
        if (document) {
            runAnalysis(document.id, document.title);
        }
    });

    init();
})();
