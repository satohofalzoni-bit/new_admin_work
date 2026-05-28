/**
 * 在表单提交、整页重定向或 location.reload 之后恢复纵向滚动与 .table-wrap 横向滚动。
 * - 全局监听 submit（捕获阶段）保存当前视角
 * - 加载后按「规范化 pathname + query」匹配 sessionStorage 并恢复，随后清除键
 * - 程序化 reload / 指定 URL 跳转前请调用 preserveScrollForNextLoad(可选目标 href)
 */
(function () {
    'use strict';

    function canonicalPathQsFromUrl(u) {
        try {
            var keys = [];
            u.searchParams.forEach(function (_, k) {
                if (keys.indexOf(k) === -1) keys.push(k);
            });
            keys.sort();
            var next = new URLSearchParams();
            keys.forEach(function (k) {
                u.searchParams.getAll(k).forEach(function (v) {
                    next.append(k, v);
                });
            });
            var qs = next.toString();
            return u.pathname + (qs ? '?' + qs : '');
        } catch (e) {
            return u.pathname + (u.search || '');
        }
    }

    function currentPathQs() {
        return canonicalPathQsFromUrl(new URL(window.location.href));
    }

    function storageKeys(pathQs) {
        return {
            v: 'appPreserveVY:' + pathQs,
            x: 'appPreserveVX:' + pathQs,
            h: 'appPreserveTH:' + pathQs,
        };
    }

    function saveScrollForPath(pathQs) {
        var keys = storageKeys(pathQs);
        var y = window.scrollY || window.pageYOffset || document.documentElement.scrollTop || 0;
        var x = window.scrollX || window.pageXOffset || document.documentElement.scrollLeft || 0;
        try {
            sessionStorage.setItem(keys.v, String(y));
            sessionStorage.setItem(keys.x, String(x));
            var wrap = document.querySelector('.table-wrap');
            if (wrap) {
                sessionStorage.setItem(keys.h, String(wrap.scrollLeft));
            } else {
                sessionStorage.removeItem(keys.h);
            }
        } catch (e) {}
    }

    function restoreScrollForCurrentPage() {
        var pathQs = currentPathQs();
        var keys = storageKeys(pathQs);
        var rawY = null;
        var rawX = null;
        var rawH = null;
        try {
            rawY = sessionStorage.getItem(keys.v);
            rawX = sessionStorage.getItem(keys.x);
            rawH = sessionStorage.getItem(keys.h);
        } catch (e) {}
        if (rawY === null && rawH === null) return;

        function apply() {
            if (rawY !== null) {
                var ny = parseInt(rawY, 10) || 0;
                var nx = rawX !== null ? parseInt(rawX, 10) || 0 : 0;
                window.scrollTo(nx, ny);
            }
            if (rawH !== null) {
                var wrap = document.querySelector('.table-wrap');
                if (wrap) {
                    wrap.scrollLeft = parseInt(rawH, 10) || 0;
                }
            }
        }

        apply();
        requestAnimationFrame(apply);
        requestAnimationFrame(function () {
            requestAnimationFrame(apply);
        });
        setTimeout(apply, 0);
        setTimeout(apply, 50);
        setTimeout(apply, 120);

        try {
            sessionStorage.removeItem(keys.v);
            sessionStorage.removeItem(keys.x);
            sessionStorage.removeItem(keys.h);
        } catch (e) {}
    }

    function onSubmitCapture(ev) {
        var form = ev.target;
        if (!form || form.tagName !== 'FORM') return;
        saveScrollForPath(currentPathQs());
    }

    /**
     * @param {string} [optionalHref] 若即将跳转到与当前地址栏不同的 URL，传入完整或相对地址以便与落地页匹配同一存储键
     */
    window.preserveScrollForNextLoad = function (optionalHref) {
        var pathQs;
        if (optionalHref) {
            try {
                pathQs = canonicalPathQsFromUrl(new URL(optionalHref, window.location.origin));
            } catch (e) {
                pathQs = currentPathQs();
            }
        } else {
            pathQs = currentPathQs();
        }
        saveScrollForPath(pathQs);
    };

    try {
        if (history.scrollRestoration) history.scrollRestoration = 'manual';
    } catch (e) {}

    document.addEventListener('submit', onSubmitCapture, true);

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', restoreScrollForCurrentPage);
    } else {
        restoreScrollForCurrentPage();
    }

    window.addEventListener('pageshow', function (ev) {
        if (ev.persisted) restoreScrollForCurrentPage();
    });
})();
