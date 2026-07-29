"""Evaluation helpers that are too heavy for a management command's ``handle()``
to own directly — currently just :mod:`services.eval.pipeline_live`, backing
``manage.py eval_pipeline_live``.
"""
