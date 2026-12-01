function toggle(header) {
    const details = header.nextElementSibling;
    details.classList.toggle('open');
    const arrow = header.querySelector('.tool-toggle');
    arrow.textContent = details.classList.contains('open') ? '\u25B2' : '\u25BC';
}

// Expand all if URL has #expand
if (location.hash === '#expand') {
    document.querySelectorAll('.tool-details').forEach(d => d.classList.add('open'));
    document.querySelectorAll('.tool-toggle').forEach(a => a.textContent = '\u25B2');
}
