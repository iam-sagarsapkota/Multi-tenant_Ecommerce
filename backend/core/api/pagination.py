from rest_framework import pagination


class CursorPagination(pagination.CursorPagination):
    """PRD §9: cursor pagination, ?cursor=&page_size= (max 100), newest first."""

    page_size = 20
    page_size_query_param = "page_size"
    max_page_size = 100
    ordering = "-created_at"
