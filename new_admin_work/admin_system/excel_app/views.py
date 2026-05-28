from django.shortcuts import render, redirect, get_object_or_404
from django.http import JsonResponse
from django.urls import reverse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST
from django.contrib import messages
from django.core.paginator import Paginator
from django.db import transaction, OperationalError
from django.db.models import Q
from django.conf import settings
from core.models import KnowledgeCategory, Document

from .models import ExcelUpload, ExcelUploadRow, Article, DeepSeekArticle, RewriteCopywriting, CopywritingPrompt
from .forms import ExcelUploadForm
from .deepseek_service import generate_deepseek_docx, regenerate_deepseek_docx
from .rewrite_service import generate_rewrite_copywriting
from .services import (
    ArticleGenerator,
    build_kb_parameter_overrides,
    create_knowledge_dataset_and_upload,
    extract_article_http_link,
    list_coze_datasets,
    list_coze_workspaces_public,
)
from django.core.files.base import ContentFile
from .decorators import excel_superuser_required

import os
import json
import time

DOC_CAT_ENTERPRISE = 'enterprise'
DOC_CAT_BUSINESS = 'business'
DOC_CAT_LABELS = {
    DOC_CAT_ENTERPRISE: '企业知识库',
    DOC_CAT_BUSINESS: '业务知识库',
}


def retry_on_db_lock(max_retries=3, delay=0.5):
    def decorator(func):
        def wrapper(*args, **kwargs):
            for retry in range(max_retries):
                try:
                    return func(*args, **kwargs)
                except OperationalError as e:
                    if 'database is locked' in str(e).lower():
                        if retry < max_retries - 1:
                            time.sleep(delay * (2 ** retry))
                            continue
                    raise
            return func(*args, **kwargs)
        return wrapper
    return decorator


def _filter_row_columns(row_data: dict, selected_columns) -> dict:
    if not selected_columns:
        return dict(row_data or {})
    return {k: row_data[k] for k in selected_columns if k in row_data}


def _parse_document_ids(raw) -> list:
    if not isinstance(raw, list):
        return []
    out = []
    for x in raw:
        try:
            out.append(int(x))
        except (TypeError, ValueError):
            continue
    return out


def _parse_batch_body(request):
    body = {}
    if request.body:
        try:
            body = json.loads(request.body)
        except json.JSONDecodeError:
            body = {}
    selected_columns = body.get('selected_columns') or []
    document_ids = _parse_document_ids(body.get('document_ids') or body.get('knowledge_doc_ids'))
    prompt_id = body.get('prompt_id')
    return selected_columns, document_ids, prompt_id


def _import_excel_to_rows(excel_upload: ExcelUpload) -> None:
    """从已上传文件解析并写入 ExcelUploadRow（覆盖该 upload 已有行）。"""
    from .services import ExcelReader

    reader = ExcelReader(excel_upload.file.path)
    headers = reader.get_headers()
    rows = reader.read_rows()
    reader.close()

    excel_upload.column_headers = headers
    excel_upload.save(update_fields=['column_headers'])
    excel_upload.table_rows.all().delete()
    bulk = [
        ExcelUploadRow(
            excel_upload=excel_upload,
            row_order=idx + 1,
            data=dict(row_info.get('data') or {}),
        )
        for idx, row_info in enumerate(rows)
    ]
    if bulk:
        ExcelUploadRow.objects.bulk_create(bulk)


def _get_upload_table_rows(excel_upload: ExcelUpload):
    qs = excel_upload.table_rows.order_by('row_order', 'id')
    if qs.exists():
        return list(qs)
    if excel_upload.file and os.path.exists(excel_upload.file.path):
        _import_excel_to_rows(excel_upload)
        return list(excel_upload.table_rows.order_by('row_order', 'id'))
    return []


def _renumber_upload_rows(excel_upload: ExcelUpload) -> None:
    for idx, row in enumerate(excel_upload.table_rows.order_by('row_order', 'id')):
        new_order = idx + 1
        if row.row_order != new_order:
            row.row_order = new_order
            row.save(update_fields=['row_order'])


def _deepseek_article_status_for_record(article: DeepSeekArticle) -> str:
    """返回表格行展示用生文状态：pending / generated / deleted。"""
    if article.status == 'deleted':
        return 'deleted'
    if article.status == 'success' and (article.article_text or article.docx_file):
        return 'generated'
    return 'pending'


def _deepseek_status_by_row_order(excel_upload) -> dict:
    """按 row_order 取最新一条 DeepSeek 记录的生文状态。"""
    status_map = {}
    articles = (
        DeepSeekArticle.objects.filter(excel_upload=excel_upload)
        .order_by('row_number', '-created_at', '-id')
    )
    for article in articles:
        if article.row_number in status_map:
            continue
        status_map[article.row_number] = {
            'article_status': _deepseek_article_status_for_record(article),
            'deepseek_article_id': article.id,
            'download_url': article.docx_file.url if article.docx_file else '',
        }
    return status_map


def _excel_preview_payload(excel_upload):
    """返回首页表格预览数据（优先读数据库中的可编辑行）。"""
    table_rows = _get_upload_table_rows(excel_upload)
    headers = list(excel_upload.column_headers or [])
    if not headers and table_rows:
        keys = []
        seen = set()
        for row in table_rows:
            for k in (row.data or {}).keys():
                if k not in seen:
                    seen.add(k)
                    keys.append(k)
        headers = keys
        excel_upload.column_headers = headers
        excel_upload.save(update_fields=['column_headers'])

    article_status_map = _deepseek_status_by_row_order(excel_upload)
    file_name = os.path.basename(excel_upload.file.name) if excel_upload.file else '表格数据'
    client = excel_upload.client
    return {
        'upload_id': excel_upload.id,
        'file_name': file_name,
        'client_id': client.id if client else None,
        'client_name': client.name if client else '',
        'uploaded_at': excel_upload.uploaded_at.strftime('%Y-%m-%d %H:%M'),
        'processed': excel_upload.processed,
        'data': {
            'headers': headers,
            'rows': [
                {
                    'id': row.id,
                    'row_order': row.row_order,
                    'data': row.data or {},
                    **article_status_map.get(
                        row.row_order,
                        {
                            'article_status': 'pending',
                            'deepseek_article_id': None,
                            'download_url': '',
                        },
                    ),
                }
                for row in table_rows
            ],
        },
    }


def _row_data_by_index(excel_upload, row_index: int) -> dict:
    rows = _get_upload_table_rows(excel_upload)
    idx = int(row_index)
    if idx < 0 or idx >= len(rows):
        raise IndexError('行索引无效')
    return dict(rows[idx].data or {})


def _row_order_by_index(excel_upload, row_index: int) -> int:
    rows = _get_upload_table_rows(excel_upload)
    idx = int(row_index)
    if idx < 0 or idx >= len(rows):
        raise IndexError('行索引无效')
    return rows[idx].row_order


@excel_superuser_required
@require_GET
def knowledge_datasets_api(request):
    """侧栏「选择知识库」：代理调用扣子 Open API 列举 datasets（需 PAT 含知识库权限或有效 OAuth）。"""
    try:
        space_id = (request.GET.get('space_id') or '').strip() or None
        payload = list_coze_datasets(space_id=space_id)
        return JsonResponse(payload, json_dumps_params={'ensure_ascii': False})
    except Exception as e:
        return JsonResponse(
            {
                'success': False,
                'message': f'加载知识库列表失败：{e}',
                'datasets': [],
            },
            status=200,
            json_dumps_params={'ensure_ascii': False},
        )


@excel_superuser_required
@require_GET
def coze_workspaces_api(request):
    """新建知识库时下拉：列举团队空间。"""
    try:
        return JsonResponse(list_coze_workspaces_public(), json_dumps_params={'ensure_ascii': False})
    except Exception as e:
        return JsonResponse(
            {'success': False, 'message': str(e), 'workspaces': []},
            status=200,
            json_dumps_params={'ensure_ascii': False},
        )


@excel_superuser_required
@require_POST
def create_knowledge_dataset_api(request):
    """multipart：name、可选 description / space_id、file"""
    max_bytes = getattr(settings, 'COZE_KB_UPLOAD_MAX_BYTES', 25 * 1024 * 1024)
    name = request.POST.get('name', '').strip()
    description = request.POST.get('description', '').strip()
    space_id = request.POST.get('space_id', '').strip() or None
    upload = request.FILES.get('file')
    if not name:
        return JsonResponse({'success': False, 'message': '请填写知识库名称'})
    if not upload:
        return JsonResponse({'success': False, 'message': '请选择要上传的文件'})
    raw = upload.read()
    if len(raw) > max_bytes:
        mb = max(max_bytes // (1024 * 1024), 1)
        return JsonResponse({'success': False, 'message': f'文件过大（单文件上限约 {mb} MB）'})
    result = create_knowledge_dataset_and_upload(
        name,
        upload.name,
        raw,
        description=description or None,
        space_id=space_id,
    )
    return JsonResponse(result)


def _filtered_upload_queryset(client_id: str = ''):
    qs = ExcelUpload.objects.select_related('client').order_by('-uploaded_at')
    if client_id:
        qs = qs.filter(client_id=int(client_id))
    return qs


def _filtered_kb_document_queryset(client_id: str = '', document_category: str = None):
    qs = Document.objects.select_related('client', 'category').order_by('-uploaded_at')
    if client_id:
        cid = int(client_id)
        qs = qs.filter(Q(client_id=cid) | Q(category_id=cid))
    if document_category in (DOC_CAT_ENTERPRISE, DOC_CAT_BUSINESS):
        qs = qs.filter(document_category=document_category)
    return qs


def _parse_document_category(value, default=DOC_CAT_BUSINESS):
    value = (value or '').strip()
    if value in (DOC_CAT_ENTERPRISE, DOC_CAT_BUSINESS):
        return value
    if value in DOC_CAT_LABELS.values():
        for code, label in DOC_CAT_LABELS.items():
            if value == label:
                return code
    return default


def _client_enterprise_document(client: KnowledgeCategory):
    return _filtered_kb_document_queryset(str(client.id), DOC_CAT_ENTERPRISE).first()


def _kb_document_item(doc: Document) -> dict:
    client = doc.client or doc.category
    file_name = os.path.basename(doc.file.name) if doc.file else ''
    return {
        'id': doc.id,
        'title': doc.document_display_name or file_name or f'文档{doc.id}',
        'client_id': client.id if client else None,
        'client_name': client.name if client else '—',
        'file_name': file_name,
        'document_category': doc.get_document_category_display(),
        'document_category_code': doc.document_category,
        'uploaded_at': doc.uploaded_at.strftime('%Y-%m-%d %H:%M'),
    }


@excel_superuser_required
@require_GET
def excel_knowledge_base_list_api(request):
    """管理知识库：列出已上传文档（可按客户、类型筛选）。"""
    client_id = (request.GET.get('client_id') or '').strip()
    document_category = _parse_document_category(
        request.GET.get('document_category') or request.GET.get('kb_type'),
        default=None,
    )
    try:
        docs = _filtered_kb_document_queryset(client_id, document_category)[:200]
    except (ValueError, TypeError):
        return JsonResponse({'status': 'error', 'message': '无效的客户 ID'})
    return JsonResponse({
        'status': 'success',
        'items': [_kb_document_item(d) for d in docs],
    })


@excel_superuser_required
@csrf_exempt
@require_POST
def excel_knowledge_base_upload_api(request):
    """管理知识库：上传文档（企业知识库每客户仅一份，重新上传覆盖；业务知识库可多个）。"""
    client_id = (request.POST.get('client') or '').strip()
    upload = request.FILES.get('file')
    title = (request.POST.get('title') or '').strip()
    document_category = _parse_document_category(request.POST.get('document_category'))

    if not client_id:
        return JsonResponse({'status': 'error', 'message': '请选择客户'})
    if not upload:
        return JsonResponse({'status': 'error', 'message': '请选择要上传的文件'})

    try:
        client = KnowledgeCategory.objects.get(id=int(client_id))
    except (KnowledgeCategory.DoesNotExist, ValueError, TypeError):
        return JsonResponse({'status': 'error', 'message': '客户不存在'})

    if not title:
        if document_category == DOC_CAT_ENTERPRISE:
            title = f'{client.name}企业知识库'
        else:
            title = os.path.splitext(upload.name)[0] or upload.name

    if document_category == DOC_CAT_ENTERPRISE:
        existing = _client_enterprise_document(client)
        if existing:
            if existing.file:
                existing.file.delete(save=False)
            existing.title = title
            existing.file = upload
            existing.uploaded_by = request.user
            existing.client = client
            existing.category = client
            existing.save()
            message = '企业知识库已更新（已覆盖原文件）'
            doc = existing
        else:
            doc = Document.objects.create(
                title=title,
                file=upload,
                client=client,
                category=client,
                uploaded_by=request.user,
                document_category=DOC_CAT_ENTERPRISE,
            )
            message = '企业知识库上传成功'
    else:
        doc = Document.objects.create(
            title=title,
            file=upload,
            client=client,
            category=client,
            uploaded_by=request.user,
            document_category=DOC_CAT_BUSINESS,
        )
        message = '业务知识库上传成功'

    return JsonResponse({
        'status': 'success',
        'message': message,
        'item': _kb_document_item(doc),
    })


@excel_superuser_required
@csrf_exempt
@require_POST
def excel_knowledge_base_delete_api(request, doc_id):
    doc = get_object_or_404(Document, id=doc_id)
    try:
        if doc.file:
            doc.file.delete(save=False)
        doc.delete()
        return JsonResponse({'status': 'success', 'message': '已删除'})
    except Exception as e:
        return JsonResponse({'status': 'error', 'message': str(e)})


@excel_superuser_required
@require_GET
def knowledge_documents_api(request, upload_id):
    """列出可供生文参考的已上传文档（优先当前表格所属客户）。"""
    excel_upload = get_object_or_404(ExcelUpload, id=upload_id)
    qs = _filtered_kb_document_queryset('')
    if excel_upload.client_id:
        cid = str(excel_upload.client_id)
        qs = _filtered_kb_document_queryset(cid)
    items = [_kb_document_item(d) for d in qs[:200]]
    return JsonResponse({
        'status': 'success',
        'client_id': excel_upload.client_id,
        'client_name': excel_upload.client.name if excel_upload.client else '',
        'items': items,
    })


@excel_superuser_required
@require_GET
def upload_preview_api(request, upload_id):
    """表格列表点击：加载指定 Excel 到预览区，并写入 session。"""
    excel_upload = get_object_or_404(ExcelUpload, id=upload_id)
    try:
        payload = _excel_preview_payload(excel_upload)
        request.session['current_upload_id'] = excel_upload.id
        return JsonResponse({'status': 'success', **payload})
    except Exception as e:
        return JsonResponse({'status': 'error', 'message': str(e)})


@excel_superuser_required
def index(request):
    form = ExcelUploadForm()
    client_filter_id = (request.GET.get('client_id') or '').strip()
    try:
        recent_uploads = _filtered_upload_queryset(client_filter_id)[:100]
    except (ValueError, TypeError):
        client_filter_id = ''
        recent_uploads = _filtered_upload_queryset('')[:100]

    return render(request, 'excel_app/index.html', {
        'form': form,
        'recent_uploads': recent_uploads,
        'excel_clients': KnowledgeCategory.objects.order_by('name'),
        'client_filter_id': client_filter_id,
        'highlight_upload_id': request.session.get('current_upload_id'),
    })


@excel_superuser_required
@retry_on_db_lock(max_retries=3, delay=0.5)
def upload_excel(request):
    if request.method == 'POST':
        form = ExcelUploadForm(request.POST, request.FILES)
        if form.is_valid():
            excel_upload = form.save()

            try:
                _import_excel_to_rows(excel_upload)
                payload = _excel_preview_payload(excel_upload)

                request.session['current_upload_id'] = excel_upload.id

                return JsonResponse({
                    'status': 'success',
                    'upload_id': excel_upload.id,
                    'file_name': payload['file_name'],
                    'client_id': payload['client_id'],
                    'client_name': payload['client_name'],
                    'uploaded_at': excel_upload.uploaded_at.strftime('%Y-%m-%d %H:%M'),
                    'processed': excel_upload.processed,
                    'data': payload['data'],
                })

            except Exception as e:
                excel_upload.delete()
                return JsonResponse({
                    'status': 'error',
                    'message': f'读取Excel文件失败: {str(e)}'
                })
        else:
            errors = form.errors.get('client') or form.errors.get('file')
            message = '请选择客户并上传有效的 Excel 文件。'
            if errors:
                message = errors[0] if isinstance(errors, list) else str(errors)
            return JsonResponse({
                'status': 'error',
                'message': message,
            })
    
    return JsonResponse({
        'status': 'error',
        'message': '仅支持POST请求'
    })


@excel_superuser_required
def process_excel(request, upload_id):
    excel_upload = get_object_or_404(ExcelUpload, id=upload_id)
    
    if excel_upload.processed:
        messages.info(request, '该文件已经处理过了。')
        return redirect(reverse('excel_app:view_results', kwargs={'upload_id': upload_id}))
    
    return render(request, 'excel_app/process.html', {
        'excel_upload': excel_upload
    })


@excel_superuser_required
@csrf_exempt
@require_POST
@retry_on_db_lock(max_retries=3, delay=0.5)
def start_processing(request, upload_id):
    excel_upload = get_object_or_404(ExcelUpload, id=upload_id)

    if excel_upload.processed:
        return JsonResponse({
            'status': 'error',
            'message': '该文件已经处理过了'
        })

    try:
        selected_columns, document_ids, prompt_id = _parse_batch_body(request)

        if not selected_columns:
            return JsonResponse({'status': 'error', 'message': '请至少选择一列'})

        table_rows = _get_upload_table_rows(excel_upload)
        if not table_rows:
            return JsonResponse({'status': 'error', 'message': '表格中没有数据行'})

        success_count = 0
        error_count = 0

        for row in table_rows:
            row_data = _filter_row_columns(row.data or {}, selected_columns)
            row_number = row.row_order
            try:
                result = generate_deepseek_docx(
                    row_data=row_data,
                    upload_id=upload_id,
                    row_number=row_number,
                    document_ids=document_ids,
                    prompt_id=prompt_id,
                    selected_columns=selected_columns,
                )
                if result.get('success'):
                    success_count += 1
                else:
                    error_count += 1
                    DeepSeekArticle.objects.create(
                        excel_upload=excel_upload,
                        row_number=row_number,
                        input_data=row_data,
                        status='error',
                        error_message=result.get('message') or '生文失败',
                    )
            except Exception as e:
                error_count += 1
                DeepSeekArticle.objects.create(
                    excel_upload=excel_upload,
                    row_number=row_number,
                    input_data=row_data,
                    status='error',
                    error_message=str(e),
                )

        excel_upload.processed = True
        excel_upload.save()

        return JsonResponse({
            'status': 'success',
            'message': f'处理完成！成功生成 {success_count} 篇，失败 {error_count} 篇。',
            'success_count': success_count,
            'error_count': error_count,
            'redirect_url': reverse('excel_app:view_results', kwargs={'upload_id': upload_id}),
        })

    except Exception as e:
        return JsonResponse({
            'status': 'error',
            'message': f'处理失败: {str(e)}'
        })


@excel_superuser_required
def view_results(request, upload_id):
    excel_upload = get_object_or_404(ExcelUpload, id=upload_id)
    articles = excel_upload.deepseek_articles.all().order_by('row_number')
    
    paginator = Paginator(articles, 10)
    page_number = request.GET.get('page', 1)
    page_obj = paginator.get_page(page_number)
    
    success_count = articles.filter(status='success').count()
    error_count = articles.filter(status='error').count()
    deleted_count = articles.filter(status='deleted').count()
    
    return render(request, 'excel_app/results.html', {
        'excel_upload': excel_upload,
        'page_obj': page_obj,
        'success_count': success_count,
        'error_count': error_count,
        'deleted_count': deleted_count,
    })


@excel_superuser_required
def article_detail(request, article_id):
    article = get_object_or_404(Article, id=article_id)
    
    return render(request, 'excel_app/article_detail.html', {
        'article': article
    })


@excel_superuser_required
@csrf_exempt
@require_POST
@retry_on_db_lock(max_retries=3, delay=0.5)
def generate_single_article(request, upload_id, row_index):
    try:
        excel_upload = ExcelUpload.objects.get(id=upload_id)
        
        article = Article.objects.filter(
            excel_upload=excel_upload,
            row_number=int(row_index) + 1
        ).first()
        
        if not article:
            return JsonResponse({
                'status': 'error',
                'message': '文章记录不存在'
            })
        
        try:
            import json
            data = json.loads(request.body)
            
            filtered_row_data = data.get('row_data', article.input_data)

            kb_overrides = build_kb_parameter_overrides(data.get('dataset_id'))

            generator = ArticleGenerator(excel_upload.file.path)
            result = generator.coze_client.send_to_workflow(
                filtered_row_data,
                workflow_parameter_overrides=kb_overrides,
            )
            
            article.generated_article = result
            article.status = 'success'
            article.error_message = None
            article.save()

            link = extract_article_http_link(result)
            payload = {
                'status': 'success',
                'article_id': article.id,
                'message': '文章生成成功',
                'article_link': link or None,
                'generated_article': result,
            }
            return JsonResponse(payload)
        
        except Exception as e:
            article.status = 'error'
            article.error_message = str(e)
            article.save()
            
            return JsonResponse({
                'status': 'error',
                'message': str(e)
            })
    
    except Exception as e:
        return JsonResponse({
            'status': 'error',
            'message': str(e)
        })


@excel_superuser_required
@csrf_exempt
@require_POST
def deepseek_generate_api(request, upload_id, row_index):
    """DeepSeek 生文：表格已选列 → docx。"""
    excel_upload = get_object_or_404(ExcelUpload, id=upload_id)
    try:
        body = json.loads(request.body.decode('utf-8') if request.body else '{}')
    except json.JSONDecodeError:
        body = {}

    row_data = body.get('row_data') or {}
    selected_columns = body.get('selected_columns') or []
    document_ids = _parse_document_ids(body.get('document_ids') or body.get('knowledge_doc_ids'))
    prompt_id = body.get('prompt_id')
    if not selected_columns:
        return JsonResponse({'status': 'error', 'message': '请至少选择一列'})
    if row_data:
        row_data = _filter_row_columns(row_data, selected_columns)
    else:
        try:
            row_data = _filter_row_columns(_row_data_by_index(excel_upload, row_index), selected_columns)
        except IndexError:
            return JsonResponse({'status': 'error', 'message': '行索引无效'})

    try:
        result = generate_deepseek_docx(
            row_data=row_data,
            upload_id=upload_id,
            row_number=_row_order_by_index(excel_upload, row_index),
            document_ids=document_ids,
            prompt_id=prompt_id,
            selected_columns=selected_columns,
        )
        if not result.get('success'):
            return JsonResponse({'status': 'error', 'message': result.get('message') or '生文失败'})
        return JsonResponse(
            {
                'status': 'success',
                'message': 'DeepSeek 文章已生成',
                'download_url': result.get('download_url'),
                'filename': result.get('filename'),
                'article_preview': result.get('article_preview'),
                'deepseek_article_id': result.get('article_id'),
                'article_status': 'generated',
            },
            json_dumps_params={'ensure_ascii': False},
        )
    except Exception as e:
        return JsonResponse({'status': 'error', 'message': str(e)})


@excel_superuser_required
@csrf_exempt
@require_POST
def upload_row_create_api(request, upload_id):
    """新增一行（按当前表头生成空单元格）。"""
    excel_upload = get_object_or_404(ExcelUpload, id=upload_id)
    _get_upload_table_rows(excel_upload)
    headers = list(excel_upload.column_headers or [])
    if not headers:
        return JsonResponse({'status': 'error', 'message': '暂无表头，请先上传 Excel'})

    try:
        body = json.loads(request.body.decode('utf-8') if request.body else '{}')
    except json.JSONDecodeError:
        body = {}

    data = body.get('data') if isinstance(body.get('data'), dict) else {}
    row_data = {h: str(data.get(h, '') or '') for h in headers}
    max_order = excel_upload.table_rows.order_by('-row_order').values_list('row_order', flat=True).first() or 0
    row = ExcelUploadRow.objects.create(
        excel_upload=excel_upload,
        row_order=max_order + 1,
        data=row_data,
    )
    return JsonResponse(
        {
            'status': 'success',
            'row': {'id': row.id, 'row_order': row.row_order, 'data': row.data},
            'data': _excel_preview_payload(excel_upload)['data'],
        },
        json_dumps_params={'ensure_ascii': False},
    )


@excel_superuser_required
@csrf_exempt
def upload_row_update_api(request, upload_id, row_id):
    """更新单元格或整行数据。"""
    if request.method not in ('PATCH', 'PUT', 'POST'):
        return JsonResponse({'status': 'error', 'message': '不支持的请求方法'}, status=405)

    excel_upload = get_object_or_404(ExcelUpload, id=upload_id)
    row = get_object_or_404(ExcelUploadRow, id=row_id, excel_upload=excel_upload)

    try:
        body = json.loads(request.body.decode('utf-8') if request.body else '{}')
    except json.JSONDecodeError:
        return JsonResponse({'status': 'error', 'message': '无效的 JSON'})

    if isinstance(body.get('data'), dict):
        merged = dict(row.data or {})
        merged.update(body['data'])
        row.data = merged
        row.save(update_fields=['data'])
    elif 'header' in body:
        header = str(body.get('header') or '').strip()
        if not header:
            return JsonResponse({'status': 'error', 'message': '缺少列名 header'})
        merged = dict(row.data or {})
        merged[header] = '' if body.get('value') is None else str(body.get('value'))
        row.data = merged
        row.save(update_fields=['data'])
    else:
        return JsonResponse({'status': 'error', 'message': '请提供 data 或 header/value'})

    return JsonResponse(
        {
            'status': 'success',
            'row': {'id': row.id, 'row_order': row.row_order, 'data': row.data},
        },
        json_dumps_params={'ensure_ascii': False},
    )


@excel_superuser_required
@csrf_exempt
@require_POST
def upload_row_delete_api(request, upload_id, row_id):
    excel_upload = get_object_or_404(ExcelUpload, id=upload_id)
    row = get_object_or_404(ExcelUploadRow, id=row_id, excel_upload=excel_upload)
    row.delete()
    _renumber_upload_rows(excel_upload)
    return JsonResponse(
        {
            'status': 'success',
            'message': '已删除',
            'data': _excel_preview_payload(excel_upload)['data'],
        },
        json_dumps_params={'ensure_ascii': False},
    )


@excel_superuser_required
@retry_on_db_lock(max_retries=3, delay=0.5)
def delete_upload(request, upload_id):
    excel_upload = get_object_or_404(ExcelUpload, id=upload_id)
    
    try:
        file_path = excel_upload.file.path
        if os.path.exists(file_path):
            os.remove(file_path)
        
        excel_upload.delete()
        
        if request.session.get('current_upload_id') == upload_id:
            del request.session['current_upload_id']
        
        messages.success(request, '文件删除成功')
    except Exception as e:
        messages.error(request, f'删除失败: {str(e)}')
    
    return redirect(reverse('excel_app:index'))


@excel_superuser_required
@require_GET
def deepseek_article_content_json(request, article_id):
    article = get_object_or_404(DeepSeekArticle, id=article_id)
    if article.status == 'deleted':
        return JsonResponse({'status': 'error', 'message': '该生文结果已删除'}, status=404)
    text = article.article_text or ''
    title = ''
    for line in text.replace('\r\n', '\n').split('\n'):
        stripped = line.strip()
        if stripped:
            title = stripped.lstrip('#').strip()
            break
    return JsonResponse({
        'content': text,
        'row_number': article.row_number,
        'title': title,
        'download_url': article.docx_file.url if article.docx_file else '',
    })


def _soft_delete_deepseek_article(article: DeepSeekArticle) -> None:
    if article.docx_file:
        article.docx_file.delete(save=False)
    article.article_text = ''
    article.status = 'deleted'
    article.error_message = None
    article.save(update_fields=['article_text', 'status', 'error_message', 'docx_file'])


@excel_superuser_required
@csrf_exempt
@require_POST
def deepseek_article_delete_api(request, article_id):
    """软删除单条生文结果，表格数据中将显示「已删除」。"""
    article = get_object_or_404(DeepSeekArticle, id=article_id)
    try:
        _soft_delete_deepseek_article(article)
        return JsonResponse({'status': 'success', 'message': '已删除'})
    except Exception as e:
        return JsonResponse({'status': 'error', 'message': str(e)})


@excel_superuser_required
@csrf_exempt
@require_POST
def deepseek_regenerate_api(request, article_id):
    """重新生文：优先使用表格中最新行数据，覆盖当前记录。"""
    article = get_object_or_404(DeepSeekArticle, id=article_id)
    excel_upload = article.excel_upload
    row = excel_upload.table_rows.filter(row_order=article.row_number).first()
    row_data = dict(row.data) if row and row.data else dict(article.input_data or {})

    try:
        result = regenerate_deepseek_docx(article, row_data=row_data)
        if not result.get('success'):
            article.status = 'error'
            article.error_message = result.get('message') or '生文失败'
            article.save(update_fields=['status', 'error_message'])
            return JsonResponse({'status': 'error', 'message': result.get('message') or '生文失败'})
        return JsonResponse(
            {
                'status': 'success',
                'message': '重新生文完成',
                'download_url': result.get('download_url'),
                'filename': result.get('filename'),
            },
            json_dumps_params={'ensure_ascii': False},
        )
    except Exception as e:
        article.status = 'error'
        article.error_message = str(e)
        article.save(update_fields=['status', 'error_message'])
        return JsonResponse({'status': 'error', 'message': str(e)})


@excel_superuser_required
@require_GET
def article_copy_content_json(request, article_id):
    """供结果页「复制」按钮拉取正文（原模板引用了未实现路由，此处补齐）。"""
    article = get_object_or_404(Article, id=article_id)
    return JsonResponse({'content': article.generated_article or ''})


def _rewrite_item_payload(item: RewriteCopywriting) -> dict:
    return {
        'id': item.id,
        'client_id': item.client_id,
        'client_name': item.client.name if item.client else '—',
        'source_url': item.source_url,
        'knowledge_doc_ids': item.knowledge_doc_ids or [],
        'knowledge_doc_titles': item.knowledge_doc_titles(),
        'prompt_id': item.prompt_id,
        'prompt_name': item.prompt.name if item.prompt else '',
        'status': item.status,
        'error_message': item.error_message or '',
        'created_at': item.created_at.strftime('%Y-%m-%d %H:%M'),
        'download_url': item.docx_file.url if item.docx_file else '',
        'article_preview': (item.article_text or '')[:200],
    }


@excel_superuser_required
def rewrite_copywriting(request):
    client_filter_id = (request.GET.get('client_id') or '').strip()
    qs = RewriteCopywriting.objects.select_related('client', 'prompt').order_by('-created_at')
    try:
        if client_filter_id:
            qs = qs.filter(client_id=int(client_filter_id))
    except (ValueError, TypeError):
        client_filter_id = ''
    items = list(qs[:100])
    prompts = CopywritingPrompt.objects.order_by('-updated_at', '-id')
    return render(request, 'excel_app/rewrite_copywriting.html', {
        'excel_clients': KnowledgeCategory.objects.order_by('name'),
        'items': items,
        'prompts': prompts,
        'client_filter_id': client_filter_id,
    })


@excel_superuser_required
@csrf_exempt
@require_POST
def rewrite_generate_api(request):
    try:
        body = json.loads(request.body.decode('utf-8') if request.body else '{}')
    except json.JSONDecodeError:
        body = {}

    client_id = body.get('client_id')
    source_url = (body.get('source_url') or '').strip()
    document_ids = _parse_document_ids(body.get('document_ids') or body.get('knowledge_doc_ids'))
    prompt_id = body.get('prompt_id')

    if not client_id:
        return JsonResponse({'status': 'error', 'message': '请选择客户'})
    try:
        client = KnowledgeCategory.objects.get(id=int(client_id))
    except (KnowledgeCategory.DoesNotExist, ValueError, TypeError):
        return JsonResponse({'status': 'error', 'message': '客户不存在'})

    try:
        result = generate_rewrite_copywriting(
            client_id=client.id,
            source_url=source_url,
            document_ids=document_ids,
            prompt_id=prompt_id,
            user=request.user,
        )
        item = RewriteCopywriting.objects.get(id=result['item_id'])
        return JsonResponse({
            'status': 'success',
            'message': result.get('message') or '仿写完成',
            'item': _rewrite_item_payload(item),
            'download_url': result.get('download_url'),
            'filename': result.get('filename'),
            'article_preview': result.get('article_preview'),
        }, json_dumps_params={'ensure_ascii': False})
    except Exception as e:
        err_url = source_url if source_url.startswith(('http://', 'https://')) else 'http://invalid.local/'
        prompt_obj = None
        if prompt_id:
            try:
                prompt_obj = CopywritingPrompt.objects.filter(id=int(prompt_id)).first()
            except (ValueError, TypeError):
                prompt_obj = None
        RewriteCopywriting.objects.create(
            client=client,
            source_url=err_url,
            knowledge_doc_ids=document_ids,
            prompt=prompt_obj,
            status='error',
            error_message=str(e),
            created_by=request.user,
        )
        return JsonResponse({'status': 'error', 'message': str(e)})


@excel_superuser_required
@require_GET
def rewrite_content_json(request, item_id):
    item = get_object_or_404(RewriteCopywriting, id=item_id)
    text = item.article_text or ''
    title = ''
    for line in text.replace('\r\n', '\n').split('\n'):
        stripped = line.strip()
        if stripped:
            title = stripped.lstrip('#').strip()
            break
    return JsonResponse({
        'content': text,
        'title': title,
        'download_url': item.docx_file.url if item.docx_file else '',
        'source_url': item.source_url,
    })


@excel_superuser_required
@csrf_exempt
@require_POST
def rewrite_delete_api(request, item_id):
    item = get_object_or_404(RewriteCopywriting, id=item_id)
    try:
        if item.docx_file:
            item.docx_file.delete(save=False)
        item.delete()
        return JsonResponse({'status': 'success', 'message': '已删除'})
    except Exception as e:
        return JsonResponse({'status': 'error', 'message': str(e)})


FIELD_TYPE_ORIGINAL = '原创'
FIELD_TYPE_REWRITE = '仿写'


def _deepseek_history_record(article: DeepSeekArticle) -> dict:
    client = article.client
    upload = article.excel_upload
    file_label = os.path.basename(upload.file.name) if upload and upload.file else '表格'
    kb_titles = article.knowledge_doc_titles()
    return {
        'field_type': FIELD_TYPE_ORIGINAL,
        'source_kind': 'original',
        'record_id': article.id,
        'client_id': client.id if client else None,
        'client_name': client.name if client else '—',
        'summary': f'{file_label} · 第 {article.row_number} 行',
        'extra': '、'.join(kb_titles) if kb_titles else '—',
        'status': article.status,
        'error_message': article.error_message or '',
        'created_at': article.created_at,
        'download_url': article.docx_file.url if article.docx_file else '',
        'has_preview': bool(article.status == 'success' and article.article_text),
    }


def _rewrite_history_record(item: RewriteCopywriting) -> dict:
    kb_titles = item.knowledge_doc_titles()
    return {
        'field_type': FIELD_TYPE_REWRITE,
        'source_kind': 'rewrite',
        'record_id': item.id,
        'client_id': item.client_id,
        'client_name': item.client.name if item.client else '—',
        'summary': item.source_url,
        'extra': '、'.join(kb_titles) if kb_titles else '—',
        'status': item.status,
        'error_message': item.error_message or '',
        'created_at': item.created_at,
        'download_url': item.docx_file.url if item.docx_file else '',
        'has_preview': bool(item.status == 'success' and item.article_text),
    }


def _collect_generation_history(client_id: str = '', field_type: str = ''):
    records = []
    type_filter = (field_type or '').strip()

    if type_filter in ('', FIELD_TYPE_ORIGINAL, 'original'):
        qs = DeepSeekArticle.objects.select_related(
            'excel_upload', 'excel_upload__client',
        ).exclude(status='deleted').order_by('-created_at')
        if client_id:
            qs = qs.filter(excel_upload__client_id=int(client_id))
        records.extend(_deepseek_history_record(a) for a in qs)

    if type_filter in ('', FIELD_TYPE_REWRITE, 'rewrite'):
        qs = RewriteCopywriting.objects.select_related('client').order_by('-created_at')
        if client_id:
            qs = qs.filter(client_id=int(client_id))
        records.extend(_rewrite_history_record(r) for r in qs)

    records.sort(key=lambda r: r['created_at'], reverse=True)
    return records


@excel_superuser_required
def generation_history(request):
    client_filter_id = (request.GET.get('client_id') or '').strip()
    field_type_filter = (request.GET.get('field_type') or '').strip()
    try:
        if client_filter_id:
            int(client_filter_id)
    except (ValueError, TypeError):
        client_filter_id = ''
    if field_type_filter not in ('', FIELD_TYPE_ORIGINAL, FIELD_TYPE_REWRITE):
        field_type_filter = ''

    all_records = _collect_generation_history(client_filter_id, field_type_filter)
    paginator = Paginator(all_records, 20)
    page_obj = paginator.get_page(request.GET.get('page', 1))

    return render(request, 'excel_app/generation_history.html', {
        'excel_clients': KnowledgeCategory.objects.order_by('name'),
        'page_obj': page_obj,
        'client_filter_id': client_filter_id,
        'field_type_filter': field_type_filter,
        'total_count': len(all_records),
    })


@excel_superuser_required
@csrf_exempt
@require_POST
def history_delete_api(request):
    try:
        body = json.loads(request.body.decode('utf-8') if request.body else '{}')
    except json.JSONDecodeError:
        body = {}
    source_kind = (body.get('source_kind') or '').strip()
    record_id = body.get('record_id')
    if not record_id:
        return JsonResponse({'status': 'error', 'message': '缺少记录 ID'})

    try:
        if source_kind == 'original':
            article = get_object_or_404(DeepSeekArticle, id=int(record_id))
            if article.docx_file:
                article.docx_file.delete(save=False)
            article.delete()
        elif source_kind == 'rewrite':
            item = get_object_or_404(RewriteCopywriting, id=int(record_id))
            if item.docx_file:
                item.docx_file.delete(save=False)
            item.delete()
        else:
            return JsonResponse({'status': 'error', 'message': '无效的记录类型'})
        return JsonResponse({'status': 'success', 'message': '已删除'})
    except Exception as e:
        return JsonResponse({'status': 'error', 'message': str(e)})


def _parse_prompt_field_type(value, default=CopywritingPrompt.FIELD_TYPE_ORIGINAL):
    value = (value or '').strip()
    if value in (CopywritingPrompt.FIELD_TYPE_ORIGINAL, CopywritingPrompt.FIELD_TYPE_REWRITE):
        return value
    return default


def _prompt_item_payload(prompt: CopywritingPrompt) -> dict:
    return {
        'id': prompt.id,
        'name': prompt.name,
        'field_type': prompt.field_type,
        'content': prompt.content,
        'created_at': prompt.created_at.strftime('%Y-%m-%d %H:%M'),
        'updated_at': prompt.updated_at.strftime('%Y-%m-%d %H:%M'),
    }


@excel_superuser_required
def prompt_management(request):
    prompts = CopywritingPrompt.objects.order_by('-updated_at', '-id')
    return render(request, 'excel_app/prompt_management.html', {
        'prompts': prompts,
    })


@excel_superuser_required
@require_GET
def prompt_list_api(request):
    field_type = (request.GET.get('field_type') or '').strip()
    prompts = CopywritingPrompt.objects.order_by('-updated_at', '-id')
    if field_type in (CopywritingPrompt.FIELD_TYPE_ORIGINAL, CopywritingPrompt.FIELD_TYPE_REWRITE):
        prompts = prompts.filter(field_type=field_type)
    return JsonResponse({
        'status': 'success',
        'items': [_prompt_item_payload(p) for p in prompts],
    })


@excel_superuser_required
@csrf_exempt
@require_POST
def prompt_create_api(request):
    try:
        body = json.loads(request.body.decode('utf-8') if request.body else '{}')
    except json.JSONDecodeError:
        body = {}

    name = (body.get('name') or '').strip()
    content = (body.get('content') or '').strip()
    field_type = _parse_prompt_field_type(body.get('field_type'))
    if not name:
        return JsonResponse({'status': 'error', 'message': '请填写提示词名称'})
    if not content:
        return JsonResponse({'status': 'error', 'message': '请填写提示词内容'})

    prompt = CopywritingPrompt.objects.create(
        name=name,
        field_type=field_type,
        content=content,
        created_by=request.user,
    )
    return JsonResponse({
        'status': 'success',
        'message': '提示词已创建',
        'item': _prompt_item_payload(prompt),
    }, json_dumps_params={'ensure_ascii': False})


@excel_superuser_required
@csrf_exempt
@require_POST
def prompt_update_api(request, prompt_id):
    prompt = get_object_or_404(CopywritingPrompt, id=prompt_id)
    try:
        body = json.loads(request.body.decode('utf-8') if request.body else '{}')
    except json.JSONDecodeError:
        body = {}

    name = (body.get('name') or '').strip()
    content = (body.get('content') or '').strip()
    field_type = _parse_prompt_field_type(body.get('field_type'), default=prompt.field_type)
    if not name:
        return JsonResponse({'status': 'error', 'message': '请填写提示词名称'})
    if not content:
        return JsonResponse({'status': 'error', 'message': '请填写提示词内容'})

    prompt.name = name
    prompt.field_type = field_type
    prompt.content = content
    prompt.save(update_fields=['name', 'field_type', 'content', 'updated_at'])
    return JsonResponse({
        'status': 'success',
        'message': '提示词已更新',
        'item': _prompt_item_payload(prompt),
    }, json_dumps_params={'ensure_ascii': False})


@excel_superuser_required
@csrf_exempt
@require_POST
def prompt_delete_api(request, prompt_id):
    prompt = get_object_or_404(CopywritingPrompt, id=prompt_id)
    try:
        prompt.delete()
        return JsonResponse({'status': 'success', 'message': '已删除'})
    except Exception as e:
        return JsonResponse({'status': 'error', 'message': str(e)})