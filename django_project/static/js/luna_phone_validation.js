/**
 * LUNA ABAYAS — Country-Specific Mobile Number Validation for Django Templates
 * (Customer Signup, Cart/Checkout, Account Profile/Addresses, Admin Customer Edit).
 *
 * Enforces the exact same country-specific national digit limits and leading-zero
 * rules as `apps/core/phone_validation.py` and `src/phoneValidation.ts`.
 */
(function () {
  'use strict';

  var SPECS = {
    BH: { iso: 'BH', name: 'Bahrain', dialCode: '+973', callingDigits: '973', nationalLength: 8, allowsTrunkZero: false, mobileStarts: ['3', '6'], example: '3775 5046' },
    SA: { iso: 'SA', name: 'Saudi Arabia', dialCode: '+966', callingDigits: '966', nationalLength: 9, allowsTrunkZero: true, mobileStarts: ['5'], example: '50 123 4567' },
    AE: { iso: 'AE', name: 'United Arab Emirates', dialCode: '+971', callingDigits: '971', nationalLength: 9, allowsTrunkZero: true, mobileStarts: ['5'], example: '50 123 4567' },
    KW: { iso: 'KW', name: 'Kuwait', dialCode: '+965', callingDigits: '965', nationalLength: 8, allowsTrunkZero: false, mobileStarts: ['4', '5', '6', '9'], example: '5012 3456' },
    QA: { iso: 'QA', name: 'Qatar', dialCode: '+974', callingDigits: '974', nationalLength: 8, allowsTrunkZero: false, mobileStarts: ['3', '5', '6', '7'], example: '5512 3456' },
    OM: { iso: 'OM', name: 'Oman', dialCode: '+968', callingDigits: '968', nationalLength: 8, allowsTrunkZero: false, mobileStarts: ['7', '9'], example: '9123 4567' },
  };
  var SPEC_LIST = [SPECS.BH, SPECS.SA, SPECS.AE, SPECS.KW, SPECS.QA, SPECS.OM];

  function resolveSpec(raw) {
    var val = String(raw || '').trim();
    var upper = val.toUpperCase();
    if (SPECS[upper]) return SPECS[upper];
    var digits = val.replace(/\D/g, '');
    for (var i = 0; i < SPEC_LIST.length; i++) {
      if (SPEC_LIST[i].callingDigits === digits) return SPEC_LIST[i];
    }
    return SPECS.BH;
  }

  function exactLengthMsg(spec) {
    return spec.name + ' mobile numbers must contain exactly ' + spec.nationalLength + ' digits.';
  }

  function validPrefix(national, spec) {
    if (!national) return false;
    if (spec.iso === 'KW' && national.charAt(0) === '4') {
      return national.indexOf('41') === 0;
    }
    for (var i = 0; i < spec.mobileStarts.length; i++) {
      if (national.indexOf(spec.mobileStarts[i]) === 0) return true;
    }
    return false;
  }

  function validateNational(rawVal, countryVal) {
    var spec = resolveSpec(countryVal);
    var trimmed = String(rawVal || '').trim();
    if (!trimmed) {
      return { valid: false, error: 'Please enter a valid ' + spec.name + ' mobile number (e.g. ' + spec.example + ').' };
    }
    var digits = trimmed.replace(/\D/g, '');
    var stripped = digits.indexOf('00') === 0 ? digits.slice(2) : digits;
    for (var i = 0; i < SPEC_LIST.length; i++) {
      var s = SPEC_LIST[i];
      if (stripped.indexOf(s.callingDigits + s.callingDigits) === 0) {
        return { valid: false, error: 'This number contains a duplicated ' + s.name + ' country code (' + s.dialCode + '). Enter only your local mobile number.' };
      }
    }
    if (trimmed.charAt(0) === '+' || trimmed.indexOf('00') === 0) {
      if (stripped.indexOf(spec.callingDigits) === 0) {
        digits = stripped.slice(spec.callingDigits.length);
      } else {
        for (var j = 0; j < SPEC_LIST.length; j++) {
          var other = SPEC_LIST[j];
          if (other.iso !== spec.iso && stripped.indexOf(other.callingDigits) === 0) {
            return { valid: false, error: 'This number belongs to ' + other.name + ' (' + other.dialCode + '), which does not match ' + spec.name + ' (' + spec.dialCode + ').' };
          }
        }
        return { valid: false, error: 'This number does not match the selected country (' + spec.name + ' ' + spec.dialCode + ').' };
      }
    } else if (digits.indexOf(spec.callingDigits) === 0 && digits.length === spec.callingDigits.length + spec.nationalLength) {
      digits = digits.slice(spec.callingDigits.length);
    }

    if (digits.charAt(0) === '0') {
      if (spec.allowsTrunkZero && digits.length === spec.nationalLength + 1 && digits.indexOf('00') !== 0) {
        digits = digits.slice(1);
      } else if (!spec.allowsTrunkZero) {
        return { valid: false, error: spec.name + ' mobile numbers cannot start with 0 and must contain exactly ' + spec.nationalLength + ' digits.' };
      }
    }

    if (digits.length !== spec.nationalLength) {
      return { valid: false, error: exactLengthMsg(spec) };
    }
    if (!validPrefix(digits, spec)) {
      return { valid: false, error: 'Please enter a valid ' + spec.name + ' mobile number (e.g. ' + spec.dialCode + ' ' + spec.example + ').' };
    }
    return { valid: true, national: digits };
  }

  function ensureErrorEl(inputEl) {
    var container = inputEl.closest('.input-group, .luna-auth-field-row') || inputEl.parentElement;
    if (!container || !container.parentElement) return null;
    var existing = container.parentElement.querySelector('.luna-phone-inline-error');
    if (existing) return existing;
    var div = document.createElement('div');
    div.className = 'luna-phone-inline-error small text-danger mt-1 d-none';
    div.setAttribute('role', 'alert');
    container.insertAdjacentElement('afterend', div);
    return div;
  }

  function setError(errEl, inputEl, msg) {
    if (msg) {
      inputEl.setAttribute('aria-invalid', 'true');
      if (errEl) {
        errEl.textContent = msg;
        errEl.classList.remove('d-none');
      }
    } else {
      inputEl.removeAttribute('aria-invalid');
      if (errEl) {
        errEl.textContent = '';
        errEl.classList.add('d-none');
      }
    }
  }

  function bindPhonePair(selectEl, inputEl) {
    if (!inputEl || inputEl.dataset.lunaDjPhoneBound === '1') return;
    inputEl.dataset.lunaDjPhoneBound = '1';
    var errEl = ensureErrorEl(inputEl);

    function syncMeta() {
      var spec = resolveSpec(selectEl ? selectEl.value : 'BH');
      inputEl.maxLength = spec.nationalLength;
      inputEl.placeholder = spec.example;
      inputEl.setAttribute('inputmode', 'numeric');
      return spec;
    }

    syncMeta();

    inputEl.addEventListener('keydown', function (e) {
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      var nav = ['Backspace', 'Delete', 'Tab', 'Enter', 'Escape', 'ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Home', 'End'];
      if (nav.indexOf(e.key) !== -1) return;
      if (!/^[0-9]$/.test(e.key)) {
        e.preventDefault();
        return;
      }
      var spec = resolveSpec(selectEl ? selectEl.value : 'BH');
      var s = inputEl.selectionStart || 0;
      var end = inputEl.selectionEnd || 0;
      var curDigits = inputEl.value.replace(/\D/g, '');
      var selDigits = inputEl.value.slice(s, end).replace(/\D/g, '');
      if (curDigits.length - selDigits.length >= spec.nationalLength) {
        e.preventDefault();
        setError(errEl, inputEl, exactLengthMsg(spec));
      }
    });

    inputEl.addEventListener('paste', function (e) {
      var text = (e.clipboardData || window.clipboardData).getData('text') || '';
      if (!text) return;
      e.preventDefault();
      var spec = resolveSpec(selectEl ? selectEl.value : 'BH');
      var trimmed = text.trim();
      var digits = trimmed.replace(/\D/g, '');
      var stripped = digits.indexOf('00') === 0 ? digits.slice(2) : digits;

      if (trimmed.charAt(0) === '+' || trimmed.indexOf('00') === 0) {
        if (stripped.indexOf(spec.callingDigits) === 0) {
          digits = stripped.slice(spec.callingDigits.length);
        } else {
          for (var i = 0; i < SPEC_LIST.length; i++) {
            var other = SPEC_LIST[i];
            if (other.iso !== spec.iso && stripped.indexOf(other.callingDigits) === 0) {
              setError(errEl, inputEl, 'This number belongs to ' + other.name + ' (' + other.dialCode + '), which does not match ' + spec.name + ' (' + spec.dialCode + ').');
              return;
            }
          }
        }
      } else if (digits.indexOf(spec.callingDigits) === 0 && digits.length === spec.callingDigits.length + spec.nationalLength) {
        digits = digits.slice(spec.callingDigits.length);
      }

      if (spec.allowsTrunkZero && digits.charAt(0) === '0' && digits.indexOf('00') !== 0 && digits.length === spec.nationalLength + 1) {
        digits = digits.slice(1);
      }

      var start = inputEl.selectionStart || 0;
      var end = inputEl.selectionEnd || 0;
      var before = inputEl.value.slice(0, start).replace(/\D/g, '');
      var after = inputEl.value.slice(end).replace(/\D/g, '');
      var combined = before + digits + after;

      if (combined.length > spec.nationalLength) {
        inputEl.value = combined.slice(0, spec.nationalLength);
        setError(errEl, inputEl, exactLengthMsg(spec));
        return;
      }
      inputEl.value = combined;
      var res = validateNational(combined, selectEl ? selectEl.value : 'BH');
      setError(errEl, inputEl, res.valid ? '' : res.error);
    });

    inputEl.addEventListener('input', function () {
      var spec = resolveSpec(selectEl ? selectEl.value : 'BH');
      var digits = inputEl.value.replace(/\D/g, '');
      if (spec.allowsTrunkZero && digits.charAt(0) === '0' && digits.length >= 2) {
        digits = digits.replace(/^0+/, '');
      }
      if (digits.length > spec.nationalLength) {
        inputEl.value = digits.slice(0, spec.nationalLength);
        setError(errEl, inputEl, exactLengthMsg(spec));
        return;
      }
      if (inputEl.value !== digits) {
        inputEl.value = digits;
      }
      if (!digits) {
        setError(errEl, inputEl, '');
        return;
      }
      if (!spec.allowsTrunkZero && digits.charAt(0) === '0') {
        setError(errEl, inputEl, spec.name + ' mobile numbers cannot start with 0 and must contain exactly ' + spec.nationalLength + ' digits.');
        return;
      }
      if (digits.length === spec.nationalLength) {
        var check = validateNational(digits, spec.iso);
        setError(errEl, inputEl, check.valid ? '' : check.error);
      } else {
        setError(errEl, inputEl, '');
      }
    });

    if (selectEl) {
      selectEl.addEventListener('change', function () {
        var spec = syncMeta();
        var cur = inputEl.value.trim();
        if (!cur) {
          setError(errEl, inputEl, '');
          return;
        }
        var check = validateNational(cur, spec.iso);
        setError(errEl, inputEl, check.valid ? '' : check.error);
      });
    }

    var form = inputEl.form;
    if (form && form.dataset.lunaPhoneSubmitBound !== '1') {
      form.dataset.lunaPhoneSubmitBound = '1';
      form.addEventListener('submit', function (e) {
        var phoneInputs = form.querySelectorAll('input[data-luna-dj-phone-bound="1"]');
        for (var i = 0; i < phoneInputs.length; i++) {
          var inp = phoneInputs[i];
          var group = inp.closest('.input-group, .luna-auth-field-row') || inp.parentElement;
          var sel = group ? group.querySelector('select[name="phone_country"], select[name="country_code"]') : null;
          var res = validateNational(inp.value, sel ? sel.value : 'BH');
          var eEl = ensureErrorEl(inp);
          if (!res.valid) {
            e.preventDefault();
            setError(eEl, inp, res.error);
            inp.focus();
            return;
          }
          setError(eEl, inp, '');
        }
      });
    }
  }

  function initAll() {
    var selectors = document.querySelectorAll('select[name="phone_country"], select[name="country_code"]');
    for (var i = 0; i < selectors.length; i++) {
      var sel = selectors[i];
      var group = sel.closest('.input-group, .luna-auth-field-row') || sel.parentElement;
      if (!group) continue;
      var inp = group.querySelector('input[name="phone"], input[name="mobile"], input[type="tel"]');
      if (inp) bindPhonePair(sel, inp);
    }
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initAll);
  } else {
    initAll();
  }
})();
