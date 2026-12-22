const ALL_ROWS = pageData('all-rows');

function showModal(operation) {
    document.getElementById(operation + '-modal').style.display = 'flex';
}

function closeModal(operation) {
    document.getElementById(operation + '-modal').style.display = 'none';
}

document.querySelectorAll('.order-modal').forEach(modal => {
    modal.addEventListener('click', event => {
        if (event.target === modal) modal.style.display = 'none';
    });
});

function runOrderAction(operation, action, filename) {
    if (action !== 'generate' && action !== 'execute') return;
    closeModal(operation);
    if (action === 'execute' && !confirm('Выполнить обновление всех строк в базе данных?')) return;

    document.getElementById('error-box').style.display = 'none';
    document.querySelectorAll('#data-tbody tr').forEach(r => r.classList.remove('error-row'));
    showProgress();

    const formData = new FormData();
    formData.append('rows', JSON.stringify(ALL_ROWS));
    const prefix = operation === 'parent' ? '/order-parser/' : '/order-parser/labor-costs/';
    postForm(prefix + action + '-sql/start', appendCsrfToken(formData))
        .then(({ task_id }) => pollProgress('/order-parser/progress/' + task_id, data => {
            hideProgress();
            if (data.status === 'error') {
                handleErrors(data);
            } else if (action === 'generate') {
                downloadFile([data.sql], 'text/sql', filename);
            } else {
                alert(data.message);
                location.reload();
            }
        }))
        .catch(err => { hideProgress(); alert('Ошибка запроса: ' + err); });
}
