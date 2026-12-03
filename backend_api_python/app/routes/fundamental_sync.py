"""Administrative fundamental preparation endpoints."""
from flask import jsonify, request, g, send_file

from app.routes.factors import factors_blp
from app.services.fundamental_sync import start_job, status_for, set_schedule
from app.services.fundamental_coverage import coverage_for
from app.utils.auth import login_required, admin_required

_ARCHIVE_OPTIONS_SCHEMA = {
    'type': 'object',
    'properties': {
        'start_date': {'type': 'string', 'format': 'date'},
        'end_date': {'type': 'string', 'format': 'date'},
        'document_limit': {'type': 'integer', 'minimum': 1, 'maximum': 3, 'default': 3},
        'retry_failed': {'type': 'boolean', 'default': False},
    },
}
_SYNC_REQUEST_SCHEMA = {
    'type': 'object',
    'properties': {
        'mode': {'type': 'string', 'enum': ['history', 'current', 'archive'], 'default': 'history'},
        'fields': {'type': 'array', 'items': {'type': 'string'}},
        'retry_job': {'type': 'integer', 'minimum': 1},
        'incremental': {'type': 'boolean', 'default': True},
        'enabled': {'type': 'boolean'},
        'archive_options': _ARCHIVE_OPTIONS_SCHEMA,
    },
}


def invoke(fn):
    try:
        return jsonify(code=1, msg='success', data=fn())
    except ValueError as exc:
        return jsonify(code=0, msg=str(exc), data=None), 400


@factors_blp.route('/fundamentals/universe/<int:universe_id>', methods=['GET'])
@login_required
@admin_required
def universe_fundamentals(universe_id):
    raw_fields = request.args.get('fields')
    def state():
        result = status_for(g.user_id, universe_id)
        options = (result.get('job') or {}).get('options_json')
        if request.args.get('archive_start_date') or request.args.get('archive_end_date'):
            options = {'start_date': request.args.get('archive_start_date'), 'end_date': request.args.get('archive_end_date')}
        result['coverage'] = coverage_for(g.user_id, universe_id, raw_fields.split(',') if raw_fields else None,
            request.args.get('as_of'), request.args.get('mode'), archive_options=options)
        return result
    return invoke(state)


@factors_blp.route('/fundamentals/universe/<int:universe_id>/sync', methods=['POST'])
@factors_blp.doc(requestBody={'content': {'application/json': {'schema': _SYNC_REQUEST_SCHEMA}}})
@login_required
@admin_required
def sync_universe_fundamentals(universe_id):
    payload = request.get_json(silent=True) or {}
    return invoke(lambda: start_job(g.user_id, universe_id, payload.get('mode', 'history'),
                                   payload.get('fields'), payload.get('retry_job'), payload.get('incremental', True),
                                   archive_options=payload.get('archive_options')))


@factors_blp.route('/fundamentals/universe/<int:universe_id>/schedule', methods=['POST'])
@factors_blp.doc(requestBody={'content': {'application/json': {'schema': _SYNC_REQUEST_SCHEMA}}})
@login_required
@admin_required
def schedule_universe_fundamentals(universe_id):
    payload = request.get_json(silent=True) or {}
    return invoke(lambda: set_schedule(g.user_id, universe_id, payload.get('enabled'),
                                      payload.get('mode', 'history'), payload.get('fields'),
                                      archive_options=payload.get('archive_options')))


@factors_blp.route('/fundamentals/archive/documents/<int:document_id>', methods=['GET'])
@login_required
@admin_required
def original_filing_document(document_id):
    """Read a stored public filing's immutable content hash and retrieval provenance."""
    from app.services.cn_fundamental_archive import CNFundamentalArchive
    def read():
        document, _ = CNFundamentalArchive().read_document(document_id)
        return document
    return invoke(read)


@factors_blp.route('/fundamentals/archive/documents/<int:document_id>/content', methods=['GET'])
@factors_blp.doc(responses={'200': {'description': 'Hash-verified original public filing PDF',
    'content': {'application/pdf': {'schema': {'type': 'string', 'format': 'binary'}}}},
    '404': {'description': 'Original content is missing or its hash cannot be verified'}})
@login_required
@admin_required
def original_filing_content(document_id):
    """Download a hash-verified local copy of an archived public filing."""
    from app.services.cn_fundamental_archive import CNFundamentalArchive
    try:
        document, path = CNFundamentalArchive().read_document(document_id)
    except ValueError as exc:
        return jsonify(code=0, msg=str(exc), data=None), 404
    return send_file(path, mimetype='application/pdf', as_attachment=True,
                     download_name=f"filing-{document['content_hash']}.pdf")
