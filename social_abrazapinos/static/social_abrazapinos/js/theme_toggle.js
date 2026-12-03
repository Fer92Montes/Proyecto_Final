// Comparte la preferencia visual en las páginas que no tenían control de tema propio.
(function () {
    const botonesTema = document.querySelectorAll('[data-theme-toggle]');

    function aplicarTema(tema) {
        const oscuro = tema === 'dark';
        document.body.setAttribute('data-theme', oscuro ? 'dark' : 'light');

        botonesTema.forEach((boton) => {
            boton.textContent = oscuro ? '☀️' : '🌙';
            boton.setAttribute(
                'aria-label',
                oscuro ? 'Cambiar a modo claro' : 'Cambiar a modo oscuro',
            );
        });
    }

    const temaGuardado = localStorage.getItem('theme');
    aplicarTema(temaGuardado === 'dark' ? 'dark' : 'light');

    botonesTema.forEach((boton) => {
        boton.addEventListener('click', () => {
            const nuevoTema = document.body.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
            localStorage.setItem('theme', nuevoTema);
            aplicarTema(nuevoTema);
        });
    });
})();
