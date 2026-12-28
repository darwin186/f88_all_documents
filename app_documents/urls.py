# Urls for the app_documents app
from django.urls import path
from .views import CustomPasswordResetView
from . import views
from . import intake_api
from . import master_data
from . import raw_reports
from . import api_docs, bi_tables, report_api

urlpatterns = [
    path('master-data/', master_data.catalog_page, name='master_data'),
    path('master-data/gapo-directory/', master_data.gapo_directory_page, name='master_data_gapo_directory'),
    path('master-data/response-options/', master_data.response_options_page, name='master_data_response_options'),
    path('master-data/response-guidance/', master_data.response_guidance_page, name='master_data_response_guidance'),
    path('master-data/email-templates/', master_data.email_templates_page, name='master_data_email_templates'),
    path('master-data/email-templates/<int:template_id>/test/', master_data.test_email_template, name='master_data_email_template_test'),
    path('master-data/tokens/', master_data.tokens_page, name='master_data_tokens'),
    path('master-data/jobs/', master_data.queue_catalog_job, name='master_data_job_create'),
    path('master-data/jobs/<int:job_id>/', master_data.catalog_job_status, name='master_data_job_status'),
    path('master-data/jobs/<int:job_id>/download/', master_data.catalog_job_download, name='master_data_job_download'),
    path('master-data/tokens/create/', master_data.create_shop_token, name='master_data_token_create'),
    path('master-data/api-docs/', api_docs.index, name='master_data_api_docs'),
    path('master-data/api-docs/<slug:slug>/', api_docs.detail, name='master_data_api_doc'),
    path('master-data/tokens/create-report/', report_api.create_report_token, name='report_token_create'),
    # API chỉ đọc cho báo cáo (token quyền reports:read / reports:rows:read).
    path('api/reports/v1/', report_api.catalog, name='report_api_catalog'),
    path('api/reports/v1/reports/<slug:name>/', report_api.report, name='report_api_report'),
    path('api/reports/v1/datasets/<slug:name>/', report_api.dataset, name='report_api_dataset'),
    # Kéo bảng về database BI (token quyền tables:read, chỉ Super Admin cấp).
    path('api/reports/v1/tables/', bi_tables.tables, name='bi_tables'),
    path('api/reports/v1/tables/<slug:name>/', bi_tables.table_rows, name='bi_table_rows'),
    path('api/reports/v1/tables/<slug:name>/keys/', bi_tables.table_keys, name='bi_table_keys'),
    path('api/master-data/v1/shops/', master_data.shops_api, name='master_data_shops_api'),
    path('api/master-data/v1/shops/<int:shop_id>/', master_data.shop_api, name='master_data_shop_api'),
    path("", views.home_view, name="home"), 
    path('reset_password/', CustomPasswordResetView.as_view(), name='password_reset'),
    # Đường dẫn để chuyển vùng với tham số region_id
    path('switch-region/<int:region_id>/', views.switch_region, name='switch_region'),
    #Checking transaction
    path("duyet-chung-tu-v2", views.checking_transaction_view_v2, name="checking_transaction_v2"),
    path('fetch-history/<int:document_id>/', views.fetch_history, name='fetch_history'),
    path("bulk-checking", views.bulk_checking_document_view, name="bulk_checking"),
    
    # additional checking transaction 
    #Receiving transaction
    path('nhan-chung-tu-v2', views.receive_folder_view_v2, name="receiving_transaction_v2"),
    path('hen-nhan-quyen/', views.folder_appointment_report_view, name='folder_appointment_report_v2'),
    path('hen-nhan-quyen/export/', views.folder_appointment_export_view, name='folder_appointment_export'),
    path('fetch-history-receiving-v2/<int:folder_id>/', views.fetch_history_receiving_v2, name='fetch_history_receiving_v2'),
    path('receiving_additional_view/<int:folder_id>/', views.receiving_additional_view, name='receiving_additional_view'),
    path('bulk-receiving', views.bulk_receive_folder_view, name='bulk_receiving'),
    #Create Package 
    path('package-list-management', views.package_list_management_view, name='package_list_management'),
    path('package-list-management/export/', views.export_package_list_v2, name='package_list_export_v2'),
    path('package-list-management/detail/<int:package_id>/', views.package_list_detail_view, name='package_list_management_detail'),
    path('package/delete/<int:folder_id>/', views.clear_package_view, name='clear_package'),
    path('package/get-next-package-sequence/', views.get_next_package_sequence, name='get-next-package-sequence'),
    path('api/package-codes/suggest/', views.package_code_suggest, name='package_code_suggest'),
    path('api/partner-package-codes/suggest/', views.partner_package_code_suggest, name='partner_package_code_suggest'),
    path('api/packages/create-v2/', views.api_package_create_v2, name='api_package_create_v2'),
    path('api/folder/receive-v2/', views.api_receive_folder_update_v2, name='api_receive_folder_update_v2'),
    path('api/folder/<int:folder_id>/appointment-v2/', views.api_folder_appointment_v2, name='api_folder_appointment_v2'),
    path('api/folder/<int:folder_id>/note/', views.api_folder_note_v2, name='api_folder_note_v2'),
    path('api/document/<int:document_id>/note/', views.api_document_note_v2, name='api_document_note_v2'),
    path('api/package/<int:package_id>/partner/', views.api_package_partner, name='api_package_partner'),
    path('api/package/<int:package_id>/note/', views.api_package_note, name='api_package_note'),
    path('api/package/<int:package_id>/transfer/', views.api_package_transfer, name='api_package_transfer'),
    path('package/bulk-validate/', views.package_bulk_validate, name='package_bulk_validate'),
    path('package/bulk-save/', views.package_bulk_save, name='package_bulk_save'),
    path('nhan-chung-tu-v2/import', views.receiving_import_v2, name='receiving_import_v2'),
    path('nhan-chung-tu-v2/import/validate', views.receiving_import_validate, name='receiving_import_validate'),
    path('nhan-chung-tu-v2/import/save', views.receiving_import_save, name='receiving_import_save'),
    #Historical Data
    #Dashboard
    path('dashboard', views.documents_dashboard, name = 'dashboard'),
    #Request Change
    # Mượn chứng từ
    path('quan-ly-muon-chung-tu-v2/', views.borrow_document_management_v2, name='borrow_management_v2'),
    path('yeu-cau-muon-chung-tu-v2/', views.borrow_request_management_v2, name='borrow_request_management_v2'),
    path('yeu-cau-muon-chung-tu-v2/<int:request_id>/', views.borrow_request_detail_v2, name='borrow_request_detail_v2'),
    path('api/borrow-contact-recipients/search/', views.borrow_contact_recipient_search, name='borrow_contact_recipient_search'),
    path('api/borrow-requests/', views.api_borrow_request_create, name='api_borrow_request_create'),
    path('api/heartbeat/', views.api_user_heartbeat, name='api_user_heartbeat'),
    path('quan-ly-tai-khoan-ctv/', views.online_users_view, name='ctv_account_management_v2'),
    path('thong-tin-ca-nhan/', views.user_profile_v2_view, name='user_profile_v2'),
    path('phan-quyen-ui-v2/', views.ui_permission_v2_view, name='ui_permission_v2'),
    path('chi-tieu-chung-tu-v2', views.document_kpi_dashboard_v2, name='document_kpi_v2'),
    path('chi-tieu-chung-tu-v2/xuat-du-lieu/', raw_reports.report_portal, name='document_raw_export'),
    path('chi-tieu-chung-tu-v2/export-pgd', views.export_kpi_shop_detail, name='document_kpi_shop_export'),
    path('gapo/webhook/poc/', views.gapo_webhook_poc_view, name='gapo_webhook_poc'),
    path('gapo/webhook/poc/events/', views.gapo_webhook_poc_events_view, name='gapo_webhook_poc_events'),
    path('giao-dich-dam-bao/', views.gddb_registration_view, name='gddb_registration_v2'),
    path('giao-dich-dam-bao/dashboard/', views.gddb_dashboard_view, name='gddb_dashboard'),
    path('api/gddb/dashboard/', views.api_gddb_dashboard, name='api_gddb_dashboard'),
    path('quan-ly-tich-hop-du-lieu/', views.document_intake_management_view, name='document_intake_management'),
    path('quan-ly-tich-hop-du-lieu/tokens/create/', views.document_intake_token_create_view, name='document_intake_token_create'),
    path('quan-ly-tich-hop-du-lieu/tokens/<int:token_id>/revoke/', views.document_intake_token_revoke_view, name='document_intake_token_revoke'),
    path('quan-ly-tich-hop-du-lieu/tai-lieu/', views.document_intake_documentation_view, name='document_intake_documentation'),
    path('giao-dich-dam-bao/manual-intake/', views.gddb_manual_intake_view, name='gddb_manual_intake'),
    path('giao-dich-dam-bao/manual-intake/preview/', views.gddb_manual_preview_view, name='gddb_manual_preview'),
    path('giao-dich-dam-bao/export/', views.gddb_export_view, name='gddb_export'),
    path('giao-dich-dam-bao/tokens/create/', views.gddb_token_create_view, name='gddb_token_create'),
    path('giao-dich-dam-bao/tokens/<int:token_id>/revoke/', views.gddb_token_revoke_view, name='gddb_token_revoke'),
    path('giao-dich-dam-bao/identities/create/', views.gddb_identity_create_view, name='gddb_identity_create'),
    path('giao-dich-dam-bao/reasons/save/', views.gddb_reason_save_view, name='gddb_reason_save'),
    path('giao-dich-dam-bao/configuration/save/', views.gddb_configuration_save_view, name='gddb_configuration_save'),
    path('giao-dich-dam-bao/configuration/export/', views.gddb_shop_mapping_export_view, name='gddb_shop_mapping_export'),
    path('giao-dich-dam-bao/configuration/import/', views.gddb_shop_mapping_import_view, name='gddb_shop_mapping_import'),
    path('api/gddb/intake/', views.api_gddb_intake, name='api_gddb_intake'),
    path('api/gddb/claims/bulk/', views.api_gddb_bulk_claim, name='api_gddb_bulk_claim'),
    path('api/gddb/<int:registration_id>/claim/', views.api_gddb_case_claim, name='api_gddb_case_claim'),
    path('api/gddb/<int:registration_id>/update/', views.api_gddb_update, name='api_gddb_update'),
    path('api/gddb/<int:registration_id>/note/', views.api_gddb_note_update, name='api_gddb_note_update'),
    path('api/gddb/<int:registration_id>/postmini/', views.api_gddb_postmini_update, name='api_gddb_postmini_update'),
    path('api/gddb/gapo-group/send/', views.api_gddb_gapo_group_send, name='api_gddb_gapo_group_send'),
    # External, token-authenticated intake from the data-cleaning/Prefect platform.
    path('api/integrations/v1/batches/', intake_api.create_batch, name='document_intake_create_batch'),
    path('api/integrations/v1/catalog/', intake_api.catalog, name='document_intake_catalog'),
    path('api/integrations/v1/batches/<str:batch_key>/chunks/', intake_api.upload_chunk, name='document_intake_upload_chunk'),
    path('api/integrations/v1/batches/<str:batch_key>/finalize/', intake_api.finalize_batch, name='document_intake_finalize'),
    path('api/integrations/v1/batches/<str:batch_key>/', intake_api.batch_status, name='document_intake_status'),
    path('api/integrations/v1/batches/<str:batch_key>/rejections/', intake_api.batch_rejections, name='document_intake_rejections'),
]   
