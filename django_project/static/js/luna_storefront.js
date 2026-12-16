/* LUNA ABAYAS Storefront Interactive Controller (Vanilla JS — Zero React/TS/Vite) */
(function () {
  "use strict";

  const SHILA_SIZES = [
    { value: "1.5m", title: "1.5m", sub: "Petite Wrap", full: "1.5m Petite Wrap" },
    { value: "1.75m", title: "1.75m", sub: "Classic", full: "1.75m Classic" },
    { value: "2.0m", title: "2.0m", sub: "Standard Drape", full: "2.0m Standard Drape" },
    { value: "2.5m", title: "2.5m", sub: "Full Couture", full: "2.5m Full Couture" },
  ];

  const COLOUR_ALIASES = {
    "black": "midnight-black",
    "jet black": "midnight-black",
    "midnight black": "midnight-black",
    "charcoal": "midnight-black",
    "charcoal grey": "midnight-black",
    "grey": "warm-taupe",
    "gray": "warm-taupe",
    "stone grey": "warm-taupe",
    "dove grey": "warm-taupe",
    "taupe": "warm-taupe",
    "warm taupe": "warm-taupe",
    "sand": "sand-beige",
    "beige": "sand-beige",
    "sand beige": "sand-beige",
    "plum": "deep-plum",
    "purple": "deep-plum",
    "deep plum": "deep-plum",
    "brown": "espresso-brown",
    "espresso": "espresso-brown",
    "espresso brown": "espresso-brown",
    "navy": "slate-navy",
    "blue": "slate-navy",
    "navy blue": "slate-navy",
    "slate navy": "slate-navy",
    "midnight navy": "slate-navy",
    "olive": "olive-sage",
    "green": "olive-sage",
    "olive green": "olive-sage",
    "olive sage": "olive-sage",
    "pink": "dusty-rose",
    "rose": "dusty-rose",
    "blush": "dusty-rose",
    "dusty rose": "dusty-rose",
    "dusty mauve": "dusty-rose",
    "white": "ivory-cream",
    "ivory": "ivory-cream",
    "cream": "ivory-cream",
    "ivory cream": "ivory-cream",
    "burgundy": "burgundy-wine",
    "maroon": "burgundy-wine",
    "wine": "burgundy-wine",
    "burgundy wine": "burgundy-wine",
  };

  function getCookie(name) {
    const cookies = document.cookie ? document.cookie.split(";") : [];
    for (let i = 0; i < cookies.length; i += 1) {
      const part = cookies[i].trim();
      if (part.startsWith(name + "=")) {
        return decodeURIComponent(part.slice(name.length + 1));
      }
    }
    const csrfInput = document.querySelector("input[name='csrfmiddlewaretoken']");
    return csrfInput ? csrfInput.value : "";
  }

  function esc(v) {
    return String(v == null ? "" : v)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function loadCurrencyMeta() {
    const fallback = { code: "BHD", rate: 1, decimals: 3 };
    const el = document.getElementById("lunaCurrencyMetaJson");
    if (!el) return fallback;
    try {
      const parsed = JSON.parse(el.textContent || "{}");
      const code = String(parsed.code || "BHD").toUpperCase();
      const rate = Number(parsed.rate);
      const decimals = Number.isInteger(parsed.decimals) ? parsed.decimals : 3;
      if (!Number.isFinite(rate) || rate <= 0) return fallback;
      return { code: code, rate: rate, decimals: Math.max(0, Math.min(4, decimals)) };
    } catch (_err) {
      return fallback;
    }
  }

  const LUNA_CURRENCY = loadCurrencyMeta();
  window.LUNA_CURRENCY = LUNA_CURRENCY;

  function lunaFormatPrice(amountBhd, compact) {
    const raw = Number(amountBhd || 0);
    const converted = (Number.isFinite(raw) ? raw : 0) * LUNA_CURRENCY.rate;
    const dec = LUNA_CURRENCY.decimals;
    let formatted = converted.toFixed(dec);
    if (compact) {
      formatted = formatted.replace(/(\.\d*?[1-9])0+$/, "$1").replace(/\.0+$/, "");
    }
    return formatted + " " + LUNA_CURRENCY.code;
  }
  window.lunaFormatPrice = lunaFormatPrice;

  function fmtPrice(num) {
    return lunaFormatPrice(num, true);
  }

  function normColourKey(raw) {
    const cleaned = String(raw || "").trim().toLowerCase().replace(/\s+/g, " ");
    return COLOUR_ALIASES[cleaned] || cleaned.replace(/\s+/g, "-");
  }

  function normSizeKey(raw) {
    return String(raw || "").trim().toLowerCase().replace(/^size\s*/i, "");
  }

  function showToast(message, isError) {
    let host = document.getElementById("lunaStorefrontToast");
    if (!host) {
      host = document.createElement("div");
      host.id = "lunaStorefrontToast";
      host.setAttribute("role", "status");
      host.style.cssText =
        "position:fixed;bottom:84px;left:50%;transform:translateX(-50%);z-index:1120;padding:0.62rem 1.2rem;border-radius:999px;font-size:0.82rem;font-weight:600;box-shadow:0 10px 28px rgba(24,12,18,0.22);transition:opacity 180ms ease;pointer-events:none;";
      document.body.appendChild(host);
    }
    host.style.background = isError ? "#9b1c26" : "#4b1f2e";
    host.style.color = "#ffffff";
    host.textContent = message;
    host.style.opacity = "1";
    clearTimeout(host._timer);
    host._timer = setTimeout(function () {
      host.style.opacity = "0";
    }, 3200);
  }

  function updateCartBadge(count) {
    const n = Number(count || 0);
    document.querySelectorAll(".js-cart-count-badge").forEach(function (badge) {
      if (n > 0) {
        badge.textContent = String(n);
        badge.classList.remove("d-none");
      } else {
        badge.textContent = "0";
        badge.classList.add("d-none");
      }
    });
  }

  function updateWishlistCountDisplays(count) {
    const n = Math.max(0, Number(count || 0));
    document.querySelectorAll(".js-wishlist-count-badge").forEach(function (badge) {
      badge.textContent = String(n);
      badge.classList.toggle("d-none", n <= 0);
    });
    document.querySelectorAll(".js-wishlist-count-text").forEach(function (el) {
      el.textContent = String(n);
    });
  }

  function syncWishlistButtons(slug, isSaved) {
    if (!slug) return;
    document.querySelectorAll('.js-wishlist-toggle[data-slug="' + CSS.escape(slug) + '"]').forEach(function (btn) {
      btn.classList.toggle("is-saved", Boolean(isSaved));
      btn.setAttribute("aria-pressed", isSaved ? "true" : "false");
      if (btn.getAttribute("data-label-mode") === "text") {
        btn.textContent = isSaved ? "Saved in Wishlist" : "Save to Wishlist";
      } else {
        btn.setAttribute("aria-label", isSaved ? "Remove from Wishlist" : "Add to Wishlist");
        const svg = btn.querySelector("svg");
        if (svg) svg.setAttribute("fill", isSaved ? "currentColor" : "none");
      }
    });
  }

  // =========================================================================
  // 0. Global AJAX Wishlist Toggle (Zero Page Reload / Preserves Scroll)
  // =========================================================================
  document.addEventListener("click", function (e) {
    const btn = e.target.closest(".js-wishlist-toggle");
    if (!btn) return;
    e.preventDefault();
    e.stopPropagation();
    if (btn.dataset.busy === "1") return;

    const slug = btn.getAttribute("data-slug") || "";
    const url = btn.getAttribute("data-toggle-url") || (slug ? "/wishlist/toggle/" + encodeURIComponent(slug) + "/" : "");
    if (!slug || !url) return;

    btn.dataset.busy = "1";
    fetch(url, {
      method: "POST",
      headers: {
        "X-CSRFToken": getCookie("csrftoken"),
        "X-Requested-With": "XMLHttpRequest",
        Accept: "application/json",
      },
      credentials: "same-origin",
    })
      .then(function (resp) {
        return resp.json().then(function (json) {
          return { ok: resp.ok, json: json };
        });
      })
      .then(function (res) {
        if (!res.ok || !res.json || !res.json.ok) {
          showToast((res.json && res.json.error) || "Unable to update wishlist.", true);
          return;
        }
        const saved = Boolean(res.json.saved);
        syncWishlistButtons(slug, saved);
        updateWishlistCountDisplays(res.json.wishlist_count);

        if (!saved) {
          if (btn.getAttribute("data-remove-row") === "1") {
            const row = btn.closest(".js-account-wishlist-item");
            if (row) row.remove();
            const list = document.getElementById("accountWishlistList");
            if (list && !list.querySelector(".js-account-wishlist-item")) {
              list.innerHTML =
                '<p class="small text-muted mb-0">No saved abayas yet. Tap the heart icon on any abaya to save it here.</p>';
            }
          }
          const wishlistPage = btn.closest('[data-wishlist-page="1"]');
          if (wishlistPage) {
            const card = btn.closest(".luna-product-card");
            if (card) card.remove();
            const grid = document.getElementById("wishlistPageGrid");
            if (grid && !grid.querySelector(".luna-product-card")) {
              grid.outerHTML =
                '<div class="bg-white border rounded-4 p-5 text-center shadow-sm">' +
                '<p class="text-muted mb-3">Your wishlist is currently empty.</p>' +
                '<a href="/categories/" class="btn luna-btn-plum">Explore Ready-to-Wear Abayas</a>' +
                "</div>";
            }
          }
        }
        showToast(res.json.message || (saved ? "Saved to your wishlist." : "Removed from your wishlist."), false);
      })
      .catch(function () {
        showToast("Network error while updating wishlist.", true);
      })
      .finally(function () {
        btn.dataset.busy = "0";
      });
  });

  // =========================================================================
  // 1. Compact GCC Delivery Country Dropdown (Screenshot 2)
  // =========================================================================
  const deliveryBtn = document.getElementById("lunaDeliveryToggleBtn");
  const deliveryDropdown = document.getElementById("lunaDeliveryDropdown");
  const deliveryFlagEl = document.getElementById("lunaDeliveryFlag");
  const deliveryCountryEl = document.getElementById("lunaDeliveryCountry");

  function closeDeliveryDropdown() {
    if (!deliveryDropdown || !deliveryBtn) return;
    deliveryDropdown.classList.remove("is-open");
    deliveryBtn.setAttribute("aria-expanded", "false");
  }

  if (deliveryBtn && deliveryDropdown) {
    deliveryBtn.addEventListener("click", function (e) {
      e.preventDefault();
      e.stopPropagation();
      const willOpen = !deliveryDropdown.classList.contains("is-open");
      deliveryDropdown.classList.toggle("is-open", willOpen);
      deliveryBtn.setAttribute("aria-expanded", willOpen ? "true" : "false");
    });

    document.addEventListener("click", function (e) {
      if (!e.target.closest("#lunaDeliveryWrap")) {
        closeDeliveryDropdown();
      }
    });

    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape") {
        closeDeliveryDropdown();
      }
    });

    deliveryDropdown.querySelectorAll(".js-delivery-country-item").forEach(function (itemBtn) {
      itemBtn.addEventListener("click", function (e) {
        e.preventDefault();
        const countryName = itemBtn.getAttribute("data-country") || "Bahrain";
        const flag = itemBtn.getAttribute("data-flag") || "🇧🇭";
        const detailNote = itemBtn.getAttribute("data-detail-note") || "";
        const apiUrl = deliveryDropdown.getAttribute("data-api-url") || "/api/delivery-country/";

        if (deliveryFlagEl) deliveryFlagEl.textContent = flag;
        if (deliveryCountryEl) deliveryCountryEl.textContent = countryName;

        deliveryDropdown.querySelectorAll(".js-delivery-country-item").forEach(function (btn) {
          const active = btn === itemBtn;
          btn.classList.toggle("is-active", active);
          btn.setAttribute("aria-selected", active ? "true" : "false");
          const check = btn.querySelector(".luna-delivery-dd-check");
          if (check) check.classList.toggle("d-none", !active);
        });

        // Update live delivery bars anywhere on page (overlay & product detail page)
        document.querySelectorAll(".js-live-delivery-text").forEach(function (el) {
          el.innerHTML =
            '<span aria-hidden="true">' + esc(flag) + "</span> " +
            "<span>Delivery to <strong>" + esc(countryName) + "</strong> · " + esc(detailNote) + "</span>";
        });

        closeDeliveryDropdown();

        fetch(apiUrl, {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "X-CSRFToken": getCookie("csrftoken"),
          },
          body: JSON.stringify({ country: countryName }),
          credentials: "same-origin",
        })
          .then(function () {
            if (
              window.location.pathname.indexOf("/cart") === 0 ||
              window.location.pathname.indexOf("/checkout") === 0
            ) {
              window.location.reload();
            }
          })
          .catch(function () {
            // Fallback to form POST if fetch fails
            const fallbackForm = document.getElementById("lunaDeliveryFallbackForm");
            const fallbackInput = document.getElementById("lunaDeliveryFallbackCountry");
            if (fallbackForm && fallbackInput) {
              fallbackInput.value = countryName;
              fallbackForm.submit();
            }
          });
      });
    });
  }

  // =========================================================================
  // 2. Product Cards: Front | Side | Back Pill + Square Fabric Swatches (Screenshot 7)
  // =========================================================================
  document.addEventListener("click", function (e) {
    const angleBtn = e.target.closest(".js-card-angle");
    if (angleBtn) {
      e.preventDefault();
      e.stopPropagation();
      const card = angleBtn.closest(".luna-product-card");
      if (!card) return;
      const angle = angleBtn.getAttribute("data-angle") || "front";
      const img = card.querySelector(".js-card-primary-img");
      const activeSwatch = card.querySelector(".js-card-swatch.is-active");
      let src = "";
      if (activeSwatch) {
        src = activeSwatch.getAttribute("data-" + angle) || activeSwatch.getAttribute("data-front") || "";
      }
      if (!src) {
        src = angleBtn.getAttribute("data-src") || "";
      }
      if (img && src) img.src = src;
      card.querySelectorAll(".js-card-angle").forEach(function (b) {
        b.classList.toggle("is-active", b === angleBtn);
      });
      card.setAttribute("data-active-angle", angle);
      return;
    }

    const swatchBtn = e.target.closest(".js-card-swatch");
    if (swatchBtn) {
      e.preventDefault();
      e.stopPropagation();
      const card = swatchBtn.closest(".luna-product-card");
      if (!card) return;
      const activeAngle = card.getAttribute("data-active-angle") || "front";
      const img = card.querySelector(".js-card-primary-img");
      const nextSrc = swatchBtn.getAttribute("data-" + activeAngle) || swatchBtn.getAttribute("data-front") || "";
      const label = swatchBtn.getAttribute("data-colour-label") || "";
      if (img && nextSrc) img.src = nextSrc;
      card.querySelectorAll(".js-card-swatch").forEach(function (b) {
        b.classList.toggle("is-active", b === swatchBtn);
      });
      const labelEl = card.querySelector(".js-card-colour-label");
      if (labelEl && label) labelEl.textContent = label;
      card.setAttribute("data-active-colour", label);
      return;
    }
  });

  // =========================================================================
  // 3. Shared Reusable Image Zoom / Pan / Reset Controller
  //    Reused identically across Purchased/Cart Abaya Viewer, Product Zoom Lightbox,
  //    and Measurement Guide Modal.
  // =========================================================================
  const LunaImageZoomController = {
    attach: function (opts) {
      const viewport = opts && opts.viewport;
      const layer = opts && opts.layer;
      if (!viewport || !layer) {
        return { reset: function () {}, setScale: function () {}, getScale: function () { return 1; } };
      }
      const pctEl = opts.pctEl || null;
      const inBtn = opts.inBtn || null;
      const outBtn = opts.outBtn || null;
      const resetBtn = opts.resetBtn || null;
      const minScale = opts.minScale || 1;
      const maxScale = opts.maxScale || 3.5;
      const step = opts.step || 0.5;
      const toggleScale = opts.toggleScale || 2.1;

      let scale = 1;
      let tx = 0;
      let ty = 0;
      let dragging = false;
      let didDrag = false;
      let sx = 0;
      let sy = 0;
      let otx = 0;
      let oty = 0;

      function clampTranslation() {
        if (scale <= 1.02) {
          tx = 0;
          ty = 0;
          return;
        }
        const rect = viewport.getBoundingClientRect();
        const maxX = Math.max(90, rect.width * (scale - 1) * 0.65);
        const maxY = Math.max(90, rect.height * (scale - 1) * 0.65);
        tx = Math.max(-maxX, Math.min(maxX, tx));
        ty = Math.max(-maxY, Math.min(maxY, ty));
      }

      function applyTransform(animated) {
        clampTranslation();
        layer.classList.toggle("is-animated", Boolean(animated));
        layer.style.transform = "translate3d(" + tx + "px, " + ty + "px, 0) scale(" + scale + ")";
        viewport.classList.toggle("is-zoomed", scale > 1.02);
        viewport.classList.toggle("is-dragging", dragging);
        if (pctEl) pctEl.textContent = Math.round(scale * 100) + "%";
      }

      function setScale(next, animated) {
        scale = Math.max(minScale, Math.min(maxScale, Math.round(Number(next || 1) * 100) / 100));
        if (scale <= 1.02) {
          scale = 1;
          tx = 0;
          ty = 0;
        }
        applyTransform(animated);
      }

      function reset(animated) {
        scale = 1;
        tx = 0;
        ty = 0;
        dragging = false;
        didDrag = false;
        applyTransform(animated);
      }

      if (inBtn) {
        inBtn.addEventListener("click", function (e) {
          e.stopPropagation();
          setScale(scale + step, true);
        });
      }
      if (outBtn) {
        outBtn.addEventListener("click", function (e) {
          e.stopPropagation();
          setScale(scale - step, true);
        });
      }
      if (resetBtn) {
        resetBtn.addEventListener("click", function (e) {
          e.stopPropagation();
          reset(true);
        });
      }

      viewport.addEventListener(
        "wheel",
        function (e) {
          if (!e.ctrlKey && scale <= 1.02) return;
          e.preventDefault();
          setScale(scale + (e.deltaY < 0 ? 0.25 : -0.25), false);
        },
        { passive: false }
      );

      viewport.addEventListener("pointerdown", function (e) {
        if (e.button !== 0) return;
        if (e.target.closest("button")) return;
        dragging = scale > 1.02;
        didDrag = false;
        sx = e.clientX;
        sy = e.clientY;
        otx = tx;
        oty = ty;
        if (dragging) {
          if (viewport.setPointerCapture) viewport.setPointerCapture(e.pointerId);
          applyTransform(false);
        }
      });

      viewport.addEventListener("pointermove", function (e) {
        if (!dragging) return;
        const dx = e.clientX - sx;
        const dy = e.clientY - sy;
        if (Math.hypot(dx, dy) > 4) didDrag = true;
        tx = otx + dx;
        ty = oty + dy;
        applyTransform(false);
      });

      function endDrag() {
        if (dragging) {
          dragging = false;
          applyTransform(false);
        }
      }
      viewport.addEventListener("pointerup", endDrag);
      viewport.addEventListener("pointercancel", endDrag);

      viewport.addEventListener("click", function (e) {
        if (e.target.closest("button")) return;
        if (didDrag) {
          didDrag = false;
          return;
        }
        if (scale <= 1.05) setScale(toggleScale, true);
        else reset(true);
      });

      applyTransform(false);
      return {
        reset: reset,
        setScale: setScale,
        getScale: function () {
          return scale;
        },
      };
    },
  };
  window.LunaImageZoomController = LunaImageZoomController;

  // =========================================================================
  // 3a. Full-Screen Image Zoom Lightbox (Product Overlay + Product Detail Page)
  // =========================================================================
  const zoomLightbox = document.getElementById("lunaZoomLightbox");
  const zoomImg = document.getElementById("lunaZoomLbImg");
  const zoomTitleEl = document.getElementById("lunaZoomLbTitle");
  const zoomCloseBtn = document.getElementById("lunaZoomLbClose");
  const zoomPrevBtn = document.getElementById("lunaZoomLbPrev");
  const zoomNextBtn = document.getElementById("lunaZoomLbNext");
  const zoomLbController = LunaImageZoomController.attach({
    viewport: document.getElementById("lunaZoomLbViewport"),
    layer: document.getElementById("lunaZoomLbTransformLayer"),
    pctEl: document.getElementById("lunaZoomLbPct"),
    inBtn: document.getElementById("lunaZoomLbIn"),
    outBtn: document.getElementById("lunaZoomLbOut"),
    resetBtn: document.getElementById("lunaZoomLbReset"),
    minScale: 1,
    maxScale: 3.5,
    step: 0.5,
    toggleScale: 2.1,
  });

  const LIGHTBOX_ANGLE_LABELS = ["Front View", "Side View", "Back View"];
  let zoomImages = [];
  let zoomIndex = 0;
  let zoomTitleBase = "Abaya Preview";

  function renderLightboxImage() {
    if (!zoomImg || !zoomImages.length) return;
    zoomImg.src = zoomImages[zoomIndex];
    zoomLbController.reset(false);
    const hasMulti = zoomImages.length > 1;
    if (zoomPrevBtn) zoomPrevBtn.classList.toggle("d-none", !hasMulti);
    if (zoomNextBtn) zoomNextBtn.classList.toggle("d-none", !hasMulti);
    if (zoomTitleEl) {
      const angleLabel = LIGHTBOX_ANGLE_LABELS[zoomIndex] || "View " + (zoomIndex + 1);
      zoomTitleEl.textContent = hasMulti ? zoomTitleBase + " · " + angleLabel : zoomTitleBase;
    }
  }

  function openZoomLightbox(images, startIndex, titleLabel) {
    if (!zoomLightbox || !zoomImg || !images || !images.length) return;
    const filtered = images.filter(Boolean);
    if (!filtered.length) return;
    zoomImages = filtered;
    zoomIndex = Math.max(0, Math.min(startIndex || 0, zoomImages.length - 1));
    zoomTitleBase = titleLabel || "Abaya Preview";
    renderLightboxImage();
    zoomLightbox.classList.add("is-open");
  }

  function closeZoomLightbox() {
    if (!zoomLightbox) return;
    zoomLightbox.classList.remove("is-open");
    zoomLbController.reset(false);
  }

  if (zoomPrevBtn) {
    zoomPrevBtn.addEventListener("click", function (e) {
      e.stopPropagation();
      if (zoomImages.length < 2) return;
      zoomIndex = (zoomIndex + zoomImages.length - 1) % zoomImages.length;
      renderLightboxImage();
    });
  }
  if (zoomNextBtn) {
    zoomNextBtn.addEventListener("click", function (e) {
      e.stopPropagation();
      if (zoomImages.length < 2) return;
      zoomIndex = (zoomIndex + 1) % zoomImages.length;
      renderLightboxImage();
    });
  }
  if (zoomCloseBtn) zoomCloseBtn.addEventListener("click", closeZoomLightbox);
  if (zoomLightbox) {
    zoomLightbox.addEventListener("click", function (e) {
      if (e.target === zoomLightbox) closeZoomLightbox();
    });
  }
  document.addEventListener("keydown", function (e) {
    if (!zoomLightbox || !zoomLightbox.classList.contains("is-open")) return;
    if (e.key === "Escape") {
      closeZoomLightbox();
    } else if (e.key === "ArrowLeft" && zoomImages.length > 1) {
      zoomIndex = (zoomIndex + zoomImages.length - 1) % zoomImages.length;
      renderLightboxImage();
    } else if (e.key === "ArrowRight" && zoomImages.length > 1) {
      zoomIndex = (zoomIndex + 1) % zoomImages.length;
      renderLightboxImage();
    }
  });
  window.lunaOpenZoomLightbox = openZoomLightbox;

  // =========================================================================
  // 3b. Measurement Guide Illustration Viewer (Reuses Shared Zoom Controller)
  // =========================================================================
  (function initMeasurementGuideZoom() {
    const mgModal = document.getElementById("lunaMeasurementGuideModal");
    const viewport = document.getElementById("mgViewport");
    const layer = document.getElementById("mgTransformLayer");
    if (!mgModal || !viewport || !layer) return;

    const controller = LunaImageZoomController.attach({
      viewport: viewport,
      layer: layer,
      pctEl: document.getElementById("mgZoomPct"),
      inBtn: document.getElementById("mgZoomIn"),
      outBtn: document.getElementById("mgZoomOut"),
      resetBtn: document.getElementById("mgZoomReset"),
      minScale: 1,
      maxScale: 3.0,
      step: 0.4,
      toggleScale: 2.0,
    });
    mgModal.addEventListener("show.bs.modal", function () { controller.reset(false); });
    mgModal.addEventListener("hidden.bs.modal", function () { controller.reset(false); });
  })();

  // =========================================================================
  // 3c. Purchased / Cart Abaya Viewer Modal (Reuses Shared Zoom Controller)
  // =========================================================================
  (function initAbayaViewerModal() {
    const modalEl = document.getElementById("lunaAbayaViewerModal");
    if (!modalEl || typeof window.bootstrap === "undefined") return;
    const host = document.getElementById("djViewerVisualHost");
    const controller = LunaImageZoomController.attach({
      viewport: document.getElementById("djViewerViewport"),
      layer: document.getElementById("djViewerTransformLayer"),
      pctEl: document.getElementById("djViewerZoomPct"),
      inBtn: document.getElementById("djViewerZoomIn"),
      outBtn: document.getElementById("djViewerZoomOut"),
      resetBtn: document.getElementById("djViewerZoomReset"),
      minScale: 1,
      maxScale: 3.5,
      step: 0.5,
      toggleScale: 2.1,
    });
    modalEl.addEventListener("hidden.bs.modal", function () { controller.reset(false); });

    document.addEventListener("click", function (e) {
      const trigger = e.target.closest(".js-dj-view-abaya");
      if (!trigger) return;
      const raw = trigger.getAttribute("data-viewer-json");
      if (!raw) return;
      let payload;
      try {
        payload = JSON.parse(raw);
      } catch (_err) {
        return;
      }

      controller.reset(false);
      const ctxEl = document.getElementById("djAbayaViewerContext");
      const stageEl = document.getElementById("djAbayaViewerStageLabel");
      const routeEl = document.getElementById("djAbayaViewerRoute");
      const titleEl = document.getElementById("djAbayaViewerTitle");
      if (ctxEl) ctxEl.textContent = payload.source === "order" ? "Purchased Abaya" : "In Your Shopping Cart";
      if (stageEl) stageEl.textContent = payload.source === "order" ? "Purchased Abaya" : "Selected Abaya";
      if (routeEl) routeEl.textContent = payload.routeBadge || "Ready-to-Wear";
      if (titleEl) titleEl.textContent = payload.name || "LUNA Abaya";

      const orderMeta = document.getElementById("djAbayaViewerOrderMeta");
      if (orderMeta) {
        if (payload.source === "order" && payload.orderNumber) {
          orderMeta.classList.remove("d-none");
          orderMeta.innerHTML =
            '<span><strong>Order:</strong> <span class="text-plum fw-bold">' + esc(payload.orderNumber) + "</span></span>" +
            (payload.orderDate ? "<span><strong>Date:</strong> " + esc(payload.orderDate) + "</span>" : "") +
            (payload.orderStatus ? "<span><strong>Status:</strong> " + esc(payload.orderStatus) + "</span>" : "");
        } else {
          orderMeta.classList.add("d-none");
          orderMeta.innerHTML = "";
        }
      }

      const qty = Math.max(1, Number(payload.quantity || 1));
      const priceEl = document.getElementById("djAbayaViewerPrice");
      if (priceEl) {
        priceEl.innerHTML =
          '<div class="fs-5 fw-bold text-plum tabular-nums">' + esc(lunaFormatPrice(payload.lineTotalBhd, false)) + "</div>" +
          '<div class="small text-muted tabular-nums">' +
          (qty > 1 ? qty + " × " + esc(lunaFormatPrice(payload.unitPriceBhd, false)) : "Quantity: " + qty) +
          "</div>";
      }

      if (host) {
        host.innerHTML = payload.image
          ? '<img src="' + esc(payload.image) + '" alt="' + esc(payload.name) + '" class="luna-viewer-photo-img" draggable="false" />'
          : '<div class="p-4 text-center text-muted small">Selected Abaya Preview<br/><strong>' + esc(payload.name) + "</strong></div>";
      }

      const specs = Array.isArray(payload.specs) ? payload.specs : [];
      const specsEl = document.getElementById("djAbayaViewerSpecs");
      if (specsEl) {
        specsEl.innerHTML = specs
          .map(function (s) {
            return (
              '<div class="luna-viewer-spec-card ' + (s.fullWidth ? "is-full" : "") + '">' +
              '<div class="luna-viewer-spec-label">' + esc(s.label) + "</div>" +
              '<div class="luna-viewer-spec-value">' + esc(s.value) + "</div>" +
              "</div>"
            );
          })
          .join("");
      }

      const notesEl = document.getElementById("djAbayaViewerNotes");
      if (notesEl) {
        notesEl.innerHTML = payload.notes
          ? '<div class="luna-viewer-spec-card is-full"><div class="luna-viewer-spec-label">Notes &amp; Special Instructions</div><div class="luna-viewer-spec-value fw-normal">' + esc(payload.notes) + "</div></div>"
          : "";
      }

      const retBtn = document.getElementById("djAbayaViewerReturnBtn");
      if (retBtn) {
        retBtn.textContent = payload.source === "order" ? "Return to My Orders" : "Return to Shopping Cart";
      }

      window.bootstrap.Modal.getOrCreateInstance(modalEl).show();
    });
  })();

  // =========================================================================
  // 4. Compact 2-Column Product Detail Overlay Modal (Screenshots 3, 4, 5)
  // =========================================================================
  const overlayBackdrop = document.getElementById("lunaProductOverlay");
  if (!overlayBackdrop) return;

  const ov = {
    img: document.getElementById("ovMainImg"),
    stage: document.getElementById("ovStage"),
    zoomBtn: document.getElementById("ovZoomBtn"),
    prevBtn: document.getElementById("ovPrevAngle"),
    nextBtn: document.getElementById("ovNextAngle"),
    angleBtns: Array.from(overlayBackdrop.querySelectorAll(".js-ov-angle")),
    eyebrow: document.getElementById("ovEyebrow"),
    title: document.getElementById("ovTitle"),
    statusPill: document.getElementById("ovStatusPill"),
    price: document.getElementById("ovPrice"),
    closeBtn: document.getElementById("ovCloseBtn"),
    deliveryBar: document.getElementById("ovDeliveryBar"),
    soldOutBanner: document.getElementById("ovSoldOutBanner"),
    colourName: document.getElementById("ovSelectedColourName"),
    colourGrid: document.getElementById("ovColourGrid"),
    sizeGrid: document.getElementById("ovSizeGrid"),
    shilaSection: document.getElementById("ovShilaSection"),
    shilaToggleBtns: Array.from(overlayBackdrop.querySelectorAll(".js-ov-shila-toggle")),
    shilaBody: document.getElementById("ovShilaBody"),
    shilaModeBtns: Array.from(overlayBackdrop.querySelectorAll(".js-ov-shila-mode")),
    shilaAutoMatchBox: document.getElementById("ovShilaAutoMatchBox"),
    shilaMatchAlert: document.getElementById("ovShilaMatchAlert"),
    shilaOwnGrid: document.getElementById("ovShilaOwnGrid"),
    shilaSizeLabel: document.getElementById("ovShilaSizeLabel"),
    shilaSizeGrid: document.getElementById("ovShilaSizeGrid"),
    buttonsSection: document.getElementById("ovButtonsSection"),
    snapBtns: Array.from(overlayBackdrop.querySelectorAll(".js-ov-snap-btn")),
    qtyDec: document.getElementById("ovQtyDec"),
    qtyInc: document.getElementById("ovQtyInc"),
    qtyVal: document.getElementById("ovQtyVal"),
    ctaBtn: document.getElementById("ovCtaBtn"),
    guideBtn: document.getElementById("ovMeasurementGuideBtn"),
  };

  let state = {
    payload: null,
    angle: "front",
    colourIndex: 0,
    selectedSize: "54",
    includeShila: true,
    shilaMode: "match",
    selectedShilaId: "",
    shilaSize: "2.0m",
    buttons: "Full Buttons",
    quantity: 1,
  };

  function closeOverlay() {
    overlayBackdrop.classList.remove("is-open");
    document.body.style.overflow = "";
  }

  function currentColourObj() {
    const gallery = (state.payload && state.payload.product && state.payload.product.colour_gallery) || [];
    return gallery[state.colourIndex] || gallery[0] || { code: "", label: "Original", hex: "#1B191B", swatch_image: "", front: "", side: "", back: "" };
  }

  function findVariantEntry(colourLabel, sizeVal) {
    const product = state.payload && state.payload.product;
    if (!product) return null;
    const rows = Array.isArray(product.variant_availability) ? product.variant_availability : [];
    if (!rows.length) return null;
    const cKey = normColourKey(colourLabel);
    const cRaw = String(colourLabel || "").trim().toLowerCase();
    const sKey = normSizeKey(sizeVal);
    return (
      rows.find(function (r) {
        const rcRaw = String(r.colour || "").trim().toLowerCase();
        const rcKey = normColourKey(r.colour);
        const rsKey = normSizeKey(r.size);
        return (rcRaw === cRaw || rcKey === cKey) && rsKey === sKey;
      }) || null
    );
  }

  function isColourSizeInStock(colourLabel, sizeVal) {
    const product = state.payload && state.payload.product;
    if (!product || !product.in_stock) return false;
    const rows = Array.isArray(product.variant_availability) ? product.variant_availability : [];
    if (!rows.length) return false;
    const matched = findVariantEntry(colourLabel, sizeVal);
    return Boolean(matched && matched.in_stock);
  }

  function findShilaRecord(rawVal) {
    const list = (state.payload && state.payload.shila_colours) || [];
    const needle = String(rawVal || "").trim().toLowerCase();
    const needleKey = normColourKey(rawVal);
    if (!needle) return null;
    return (
      list.find(function (item) {
        return (
          String(item.colour_id || "").toLowerCase() === needle ||
          String(item.colour_id || "").toLowerCase() === needleKey ||
          String(item.colour || "").toLowerCase() === needle ||
          normColourKey(item.colour) === needleKey
        );
      }) || null
    );
  }

  function isShilaAvailableForSelection(rec, lengthKey) {
    if (!rec || rec.is_sold_out || !rec.in_stock) return false;
    const map = rec.available_lengths || {};
    if (Object.prototype.hasOwnProperty.call(map, lengthKey)) {
      return Boolean(map[lengthKey]);
    }
    if (lengthKey === "2.0m" && Object.prototype.hasOwnProperty.call(map, "2m")) {
      return Boolean(map["2m"]);
    }
    return true;
  }

  function renderAngleImage() {
    const col = currentColourObj();
    const src = col[state.angle] || col.front || "";
    if (ov.img && src) {
      ov.img.src = src;
      ov.img.alt = (state.payload && state.payload.product && state.payload.product.name ? state.payload.product.name.en : "Abaya") + " — " + state.angle;
    }
    ov.angleBtns.forEach(function (btn) {
      btn.classList.toggle("is-active", (btn.getAttribute("data-angle") || "front") === state.angle);
    });
  }

  function renderColours() {
    const product = state.payload.product;
    const gallery = product.colour_gallery || [];
    const cur = currentColourObj();
    if (ov.colourName) ov.colourName.textContent = cur.label;
    if (!ov.colourGrid) return;
    ov.colourGrid.innerHTML = gallery
      .map(function (c, idx) {
        const active = idx === state.colourIndex;
        const thumbHtml = c.swatch_image
          ? '<img src="' + esc(c.swatch_image) + '" alt="' + esc(c.label) + '" />'
          : '<span style="display:block;width:100%;height:100%;background:' + esc(c.hex || "#1B191B") + ';"></span>';
        return (
          '<button type="button" class="luna-pd-ov-colour-tile js-ov-colour-tile ' + (active ? "is-active" : "") + '" data-idx="' + idx + '">' +
          '<div class="luna-pd-ov-colour-thumb">' + thumbHtml + '<span class="luna-pd-ov-colour-check" aria-hidden="true">✓</span></div>' +
          '<span class="luna-pd-ov-colour-name">' + esc(c.label) + "</span>" +
          "</button>"
        );
      })
      .join("");
  }

  function renderSizes() {
    const product = state.payload.product;
    const curCol = currentColourObj();
    const sizes = product.available_sizes || ["50", "52", "54", "56", "58", "60", "62"];

    if (ov.sizeGrid) {
      ov.sizeGrid.innerHTML = sizes
        .map(function (sz) {
          const inStock = isColourSizeInStock(curCol.label, sz);
          const isSelected = state.selectedSize === sz;
          const label = inStock ? esc(sz) : esc(sz) + " · Out";
          return (
            '<button type="button" class="luna-pd-ov-size-btn js-ov-size-btn ' +
            (isSelected ? "is-active " : "") +
            (!inStock ? "is-out" : "") +
            '" data-size="' + esc(sz) + '"' +
            (!inStock ? " disabled" : "") +
            ">" + label + "</button>"
          );
        })
        .join("");
    }
  }

  function renderShila() {
    const product = state.payload.product;
    const cfg = product.customisation_config || {};
    const allowShila = cfg.allow_shila !== false;
    if (ov.shilaSection) ov.shilaSection.classList.toggle("d-none", !allowShila);
    if (!allowShila) return;

    ov.shilaToggleBtns.forEach(function (btn) {
      const val = btn.getAttribute("data-include") === "1";
      btn.classList.toggle("is-active", val === state.includeShila);
    });
    if (ov.shilaBody) ov.shilaBody.classList.toggle("d-none", !state.includeShila);
    if (!state.includeShila) return;

    ov.shilaModeBtns.forEach(function (btn) {
      btn.classList.toggle("is-active", btn.getAttribute("data-shila-mode") === state.shilaMode);
    });

    const curCol = currentColourObj();
    const matchedRec = findShilaRecord(curCol.label) || findShilaRecord(curCol.code);
    const activeShilaRec = state.shilaMode === "match" ? matchedRec : findShilaRecord(state.selectedShilaId);
    const matchAvailable = isShilaAvailableForSelection(matchedRec, state.shilaSize);

    if (ov.shilaAutoMatchBox) {
      ov.shilaAutoMatchBox.classList.toggle("d-none", state.shilaMode !== "match");
      if (state.shilaMode === "match") {
        const swImg = (matchedRec && matchedRec.image) || curCol.swatch_image;
        const swHtml = swImg
          ? '<img src="' + esc(swImg) + '" alt="' + esc(curCol.label) + '" />'
          : '<span style="display:block;width:100%;height:100%;background:' + esc(curCol.hex || "#1B191B") + ';"></span>';
        ov.shilaAutoMatchBox.innerHTML =
          '<div class="luna-shila-automatch-swatch">' + swHtml + "</div>" +
          "<div>Shila colour automatically matches your selected abaya colour (<strong>" + esc(curCol.label) + "</strong>).</div>";
      }
    }

    if (ov.shilaMatchAlert) {
      const showMatchAlert = state.shilaMode === "match" && !matchAvailable;
      ov.shilaMatchAlert.classList.toggle("d-none", !showMatchAlert);
      if (showMatchAlert) {
        const displayName = (matchedRec && matchedRec.colour) || curCol.label;
        ov.shilaMatchAlert.innerHTML =
          "<div><strong>Matching Shila SOLD OUT:</strong> " + esc(displayName) +
          " Shila is currently SOLD OUT. Please choose another available Shila colour or select Without Shila.</div>" +
          '<button type="button" class="luna-shila-switch-btn js-ov-switch-shila">Choose Another Shila Colour</button>';
      }
    }

    if (ov.shilaOwnGrid) {
      ov.shilaOwnGrid.classList.toggle("d-none", state.shilaMode !== "choose-own-colour");
      if (state.shilaMode === "choose-own-colour") {
        const list = state.payload.shila_colours || [];
        ov.shilaOwnGrid.innerHTML = list
          .map(function (sc) {
            const avail = isShilaAvailableForSelection(sc, state.shilaSize);
            const active = state.selectedShilaId === sc.colour_id;
            const thumb = sc.image
              ? '<img src="' + esc(sc.image) + '" alt="' + esc(sc.colour) + '" />'
              : '<span style="display:block;width:100%;height:100%;background:' + esc(sc.hex || "#1B191B") + ';"></span>';
            return (
              '<button type="button" class="luna-shila-swatch-card js-ov-shila-card ' +
              (active ? "is-active " : "") +
              (!avail ? "is-sold-out" : "") +
              '" data-shila-id="' + esc(sc.colour_id) + '"' +
              (!avail ? " disabled" : "") +
              ">" +
              '<div class="luna-shila-swatch-thumb">' + thumb + (!avail ? '<span class="luna-shila-soldout-pill">Sold Out</span>' : "") + "</div>" +
              '<span class="luna-shila-swatch-name">' + esc(sc.colour) + "</span>" +
              "</button>"
            );
          })
          .join("");
      }
    }

    const activeSizeObj = SHILA_SIZES.find(function (s) { return s.value === state.shilaSize; }) || SHILA_SIZES[2];
    if (ov.shilaSizeLabel) ov.shilaSizeLabel.textContent = activeSizeObj.full;
    if (ov.shilaSizeGrid) {
      ov.shilaSizeGrid.innerHTML = SHILA_SIZES.map(function (sz) {
        const active = sz.value === state.shilaSize;
        const lenAvail = !activeShilaRec || isShilaAvailableForSelection(activeShilaRec, sz.value);
        return (
          '<button type="button" class="luna-shila-size-card js-ov-shila-size ' + (active ? "is-active" : "") +
          '" data-shila-size="' + esc(sz.value) + '"' + (!lenAvail ? " disabled" : "") + ">" +
          '<span class="luna-shila-size-val">' + esc(sz.title) + "</span>" +
          '<span class="luna-shila-size-sub">' + esc(sz.sub) + "</span>" +
          "</button>"
        );
      }).join("");
    }
  }

  function renderHeaderAndCta() {
    const product = state.payload.product;
    const delivery = state.payload.delivery || {};
    const curCol = currentColourObj();
    const basePrice = Number(product.price_bhd || 0);
    const shilaExtra = state.includeShila && (product.customisation_config || {}).allow_shila !== false ? 3 : 0;
    const unitPrice = basePrice + shilaExtra;
    const totalPrice = unitPrice * state.quantity;

    const fabricText = (product.fabric_summary && product.fabric_summary.en) || product.material || "Abaya";
    const styleText = product.style ? product.style : "";
    if (ov.eyebrow) {
      ov.eyebrow.textContent = (fabricText + (styleText && fabricText.toLowerCase().indexOf(styleText.toLowerCase()) === -1 ? " · " + styleText : "")).toUpperCase();
    }
    if (ov.title) ov.title.textContent = (product.name && product.name.en) || "Abaya";
    if (ov.price) ov.price.textContent = fmtPrice(unitPrice);
    const shilaMetaEl = document.getElementById("ovShilaPriceMeta");
    if (shilaMetaEl) shilaMetaEl.textContent = "+" + fmtPrice(3);
    if (ov.qtyVal) ov.qtyVal.textContent = String(state.quantity);
    if (ov.deliveryBar) {
      ov.deliveryBar.innerHTML =
        '<span aria-hidden="true">' + esc(delivery.flag || "🇧🇭") + "</span>" +
        "<span>Delivery to <strong>" + esc(delivery.name || "Bahrain") + "</strong> · " + esc(delivery.detail_note || "1–2 business days · 2.500 BHD (Free over 50 BHD)") + "</span>";
    }

    const productInStock = Boolean(product.in_stock);
    const variantInStock = isColourSizeInStock(curCol.label, state.selectedSize);

    let shilaOk = true;
    if (state.includeShila && (product.customisation_config || {}).allow_shila !== false) {
      const targetRec =
        state.shilaMode === "match"
          ? findShilaRecord(curCol.label) || findShilaRecord(curCol.code)
          : findShilaRecord(state.selectedShilaId);
      shilaOk = isShilaAvailableForSelection(targetRec, state.shilaSize);
    }

    if (ov.statusPill) {
      if (!productInStock || !variantInStock) {
        ov.statusPill.className = "luna-pd-ov-status-pill is-out";
        ov.statusPill.textContent = "SOLD OUT";
      } else {
        ov.statusPill.className = "luna-pd-ov-status-pill is-in";
        ov.statusPill.textContent = "In Stock";
      }
    }

    if (ov.soldOutBanner) {
      if (!productInStock) {
        ov.soldOutBanner.innerHTML = "<strong>SOLD OUT:</strong> " + esc((product.name && product.name.en) || "This abaya") + " is currently SOLD OUT.";
        ov.soldOutBanner.classList.remove("d-none");
      } else if (!variantInStock) {
        ov.soldOutBanner.innerHTML =
          "<strong>SOLD OUT:</strong> " + esc(curCol.label) + " (Size " + esc(state.selectedSize) + ") is currently SOLD OUT. Please choose another colour or size.";
        ov.soldOutBanner.classList.remove("d-none");
      } else {
        ov.soldOutBanner.classList.add("d-none");
      }
    }

    if (ov.ctaBtn) {
      const canBuy = productInStock && variantInStock && shilaOk;
      ov.ctaBtn.disabled = !canBuy;
      if (!productInStock || !variantInStock) {
        ov.ctaBtn.textContent = "SOLD OUT";
      } else if (!shilaOk) {
        ov.ctaBtn.textContent = "Select an Available Shila or Order Without Shila";
      } else {
        ov.ctaBtn.textContent = "Add to Cart — " + fmtPrice(totalPrice);
      }
    }
  }

  function renderAllOverlay() {
    if (!state.payload) return;
    renderAngleImage();
    renderColours();
    renderSizes();
    renderShila();
    ov.snapBtns.forEach(function (btn) {
      btn.classList.toggle("is-active", btn.getAttribute("data-buttons") === state.buttons);
    });
    renderHeaderAndCta();
  }

  function openProductOverlay(slug, preselectedColour) {
    overlayBackdrop.classList.add("is-open");
    document.body.style.overflow = "hidden";
    if (ov.title) ov.title.textContent = "Loading…";
    if (ov.ctaBtn) {
      ov.ctaBtn.disabled = true;
      ov.ctaBtn.textContent = "Loading…";
    }

    fetch("/api/products/" + encodeURIComponent(slug) + "/", {
      headers: { Accept: "application/json" },
      credentials: "same-origin",
    })
      .then(function (resp) {
        if (!resp.ok) throw new Error("Product unavailable");
        return resp.json();
      })
      .then(function (data) {
        if (!data || !data.product) throw new Error("Invalid payload");
        const gallery = data.product.colour_gallery || [];
        let startColIdx = 0;
        if (preselectedColour) {
          const foundIdx = gallery.findIndex(function (c) {
            return String(c.label || "").toLowerCase() === String(preselectedColour).toLowerCase();
          });
          if (foundIdx >= 0) startColIdx = foundIdx;
        }
        const sizes = data.product.available_sizes || ["50", "52", "54", "56", "58", "60", "62"];
        const startSize = sizes.indexOf("54") >= 0 ? "54" : sizes[0] || "54";
        const firstAvailShila = (data.shila_colours || []).find(function (s) { return !s.is_sold_out && s.in_stock; });

        state = {
          payload: data,
          angle: "front",
          colourIndex: startColIdx,
          selectedSize: startSize,
          includeShila: true,
          shilaMode: "match",
          selectedShilaId: firstAvailShila ? firstAvailShila.colour_id : "",
          shilaSize: "2.0m",
          buttons: "Full Buttons",
          quantity: 1,
        };

        // Pick first in-stock size for selected colour if default 54 is out of stock (without changing colour)
        const colObj = currentColourObj();
        if (!isColourSizeInStock(colObj.label, state.selectedSize)) {
          const anyInStockSize = sizes.find(function (sz) {
            return isColourSizeInStock(colObj.label, sz);
          });
          if (anyInStockSize) state.selectedSize = anyInStockSize;
        }

        renderAllOverlay();
      })
      .catch(function () {
        closeOverlay();
        window.location.href = "/products/" + encodeURIComponent(slug) + "/";
      });
  }

  // Open Overlay when clicking View Details, Select, or Product Card photo
  document.addEventListener("click", function (e) {
    const trigger = e.target.closest(".js-open-product-overlay");
    if (!trigger) return;
    if (e.metaKey || e.ctrlKey || e.shiftKey) return;
    e.preventDefault();
    const slug = trigger.getAttribute("data-slug");
    if (!slug) return;
    const card = trigger.closest(".luna-product-card");
    const activeColour = card ? card.getAttribute("data-active-colour") || "" : "";
    openProductOverlay(slug, activeColour);
  });

  // Overlay close interactions
  if (ov.closeBtn) ov.closeBtn.addEventListener("click", closeOverlay);
  overlayBackdrop.addEventListener("click", function (e) {
    if (e.target === overlayBackdrop) closeOverlay();
  });
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape") {
      if (zoomLightbox && zoomLightbox.classList.contains("is-open")) {
        closeZoomLightbox();
      } else if (overlayBackdrop.classList.contains("is-open")) {
        closeOverlay();
      }
    }
  });

  // Angle pills, prev/next arrows, and Zoom button
  const ANGLES = ["front", "side", "back"];
  ov.angleBtns.forEach(function (btn) {
    btn.addEventListener("click", function () {
      state.angle = btn.getAttribute("data-angle") || "front";
      renderAngleImage();
    });
  });
  if (ov.prevBtn) {
    ov.prevBtn.addEventListener("click", function (e) {
      e.stopPropagation();
      const idx = (ANGLES.indexOf(state.angle) + ANGLES.length - 1) % ANGLES.length;
      state.angle = ANGLES[idx];
      renderAngleImage();
    });
  }
  if (ov.nextBtn) {
    ov.nextBtn.addEventListener("click", function (e) {
      e.stopPropagation();
      const idx = (ANGLES.indexOf(state.angle) + 1) % ANGLES.length;
      state.angle = ANGLES[idx];
      renderAngleImage();
    });
  }
  const triggerOverlayZoom = function () {
    const col = currentColourObj();
    const title = (state.payload && state.payload.product && state.payload.product.name && state.payload.product.name.en) || "Abaya Preview";
    openZoomLightbox([col.front, col.side, col.back], ANGLES.indexOf(state.angle), title);
  };
  if (ov.zoomBtn) ov.zoomBtn.addEventListener("click", function (e) { e.stopPropagation(); triggerOverlayZoom(); });
  if (ov.stage) ov.stage.addEventListener("click", triggerOverlayZoom);

  // Colour tile clicks
  if (ov.colourGrid) {
    ov.colourGrid.addEventListener("click", function (e) {
      const tile = e.target.closest(".js-ov-colour-tile");
      if (!tile) return;
      state.colourIndex = parseInt(tile.getAttribute("data-idx") || "0", 10) || 0;
      renderAllOverlay();
    });
  }

  // Gulf Size buttons
  if (ov.sizeGrid) {
    ov.sizeGrid.addEventListener("click", function (e) {
      const btn = e.target.closest(".js-ov-size-btn");
      if (!btn || btn.disabled) return;
      state.selectedSize = btn.getAttribute("data-size") || "54";
      renderSizes();
      renderHeaderAndCta();
    });
  }

  // Quantity stepper
  if (ov.qtyDec) {
    ov.qtyDec.addEventListener("click", function () {
      state.quantity = Math.max(1, state.quantity - 1);
      renderHeaderAndCta();
    });
  }
  if (ov.qtyInc) {
    ov.qtyInc.addEventListener("click", function () {
      state.quantity = Math.min(20, state.quantity + 1);
      renderHeaderAndCta();
    });
  }

  // Shila toggles, mode switch, swatch pick, size pick
  ov.shilaToggleBtns.forEach(function (btn) {
    btn.addEventListener("click", function () {
      state.includeShila = btn.getAttribute("data-include") === "1";
      renderShila();
      renderHeaderAndCta();
    });
  });
  ov.shilaModeBtns.forEach(function (btn) {
    btn.addEventListener("click", function () {
      state.shilaMode = btn.getAttribute("data-shila-mode") || "match";
      renderShila();
      renderHeaderAndCta();
    });
  });
  if (ov.shilaMatchAlert) {
    ov.shilaMatchAlert.addEventListener("click", function (e) {
      if (e.target.closest(".js-ov-switch-shila")) {
        state.shilaMode = "choose-own-colour";
        renderShila();
        renderHeaderAndCta();
      }
    });
  }
  if (ov.shilaOwnGrid) {
    ov.shilaOwnGrid.addEventListener("click", function (e) {
      const card = e.target.closest(".js-ov-shila-card");
      if (!card || card.disabled) return;
      state.selectedShilaId = card.getAttribute("data-shila-id") || "";
      renderShila();
      renderHeaderAndCta();
    });
  }
  if (ov.shilaSizeGrid) {
    ov.shilaSizeGrid.addEventListener("click", function (e) {
      const btn = e.target.closest(".js-ov-shila-size");
      if (!btn || btn.disabled) return;
      state.shilaSize = btn.getAttribute("data-shila-size") || "2.0m";
      renderShila();
      renderHeaderAndCta();
    });
  }

  // Buttons (Hidden Snap Fastening)
  ov.snapBtns.forEach(function (btn) {
    btn.addEventListener("click", function () {
      state.buttons = btn.getAttribute("data-buttons") || "Full Buttons";
      ov.snapBtns.forEach(function (b) {
        b.classList.toggle("is-active", b === btn);
      });
    });
  });

  // Measurement Guide Modal
  if (ov.guideBtn) {
    ov.guideBtn.addEventListener("click", function () {
      const guideEl = document.getElementById("lunaMeasurementGuideModal");
      if (guideEl && window.bootstrap) {
        window.bootstrap.Modal.getOrCreateInstance(guideEl).show();
      }
    });
  }

  // Validate & Submit Add to Cart via AJAX
  if (ov.ctaBtn) {
    ov.ctaBtn.addEventListener("click", function () {
      if (!state.payload || ov.ctaBtn.disabled) return;
      const formData = new FormData();
      const curCol = currentColourObj();
      formData.append("colour", curCol.label);
      formData.append("size_mode", "standard");
      formData.append("size", state.selectedSize);
      formData.append("quantity", String(state.quantity));
      formData.append("buttons", state.buttons);

      if (state.includeShila) {
        formData.append("include_shila", "on");
        formData.append("shila_size", state.shilaSize);
        formData.append("shila_colour_mode", state.shilaMode);
        formData.append("shila_colour", state.shilaMode === "match" ? "__match__" : state.selectedShilaId);
      }

      const prevText = ov.ctaBtn.textContent;
      ov.ctaBtn.disabled = true;
      ov.ctaBtn.textContent = "Adding to Cart…";

      fetch(state.payload.add_to_cart_url, {
        method: "POST",
        headers: {
          "X-CSRFToken": getCookie("csrftoken"),
          "X-Requested-With": "XMLHttpRequest",
          Accept: "application/json",
        },
        body: formData,
        credentials: "same-origin",
      })
        .then(function (resp) {
          return resp.json().then(function (json) {
            return { ok: resp.ok, json: json };
          });
        })
        .then(function (res) {
          if (res.ok && res.json && res.json.ok) {
            updateCartBadge(res.json.cart_item_count != null ? res.json.cart_item_count : res.json.cart_count);
            closeOverlay();
            showToast(res.json.message || "Added to your shopping cart.", false);
          } else {
            const errMsg = (res.json && res.json.error) || "Unable to add this item to your cart.";
            if (ov.soldOutBanner) {
              ov.soldOutBanner.textContent = errMsg;
              ov.soldOutBanner.classList.remove("d-none");
            }
            ov.ctaBtn.disabled = false;
            ov.ctaBtn.textContent = prevText;
            showToast(errMsg, true);
          }
        })
        .catch(function () {
          ov.ctaBtn.disabled = false;
          ov.ctaBtn.textContent = prevText;
          showToast("Network error while adding to cart.", true);
        });
    });
  }
})();
