"""移除 KnowledgeReviewItem 表和 candidate 状态

Revision ID: 20260506_remove_review_item
Revises: 20260529_p0_3_core_tables
Create Date: 2026-05-06

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers
revision = '20260506_remove_review_item'
down_revision = '20260529_p0_3_core_tables'
branch_labels = None
depends_on = None


def upgrade():
    """
    1. 将所有 knowledge_objects, knowledge_terms, knowledge_rules 中的 status='candidate' 改为 'confirmed'
    2. 删除 knowledge_review_items 表
    """
    
    # 更新 knowledge_objects 表中的 candidate 状态为 confirmed
    op.execute("""
        UPDATE knowledge_objects 
        SET status = 'confirmed' 
        WHERE status = 'candidate'
    """)
    
    # 更新 knowledge_terms 表中的 candidate 状态为 confirmed
    op.execute("""
        UPDATE knowledge_terms 
        SET status = 'confirmed' 
        WHERE status = 'candidate'
    """)
    
    # 更新 knowledge_rules 表中的 candidate 状态为 confirmed
    op.execute("""
        UPDATE knowledge_rules 
        SET status = 'confirmed' 
        WHERE status = 'candidate'
    """)
    
    # 更新 knowledge_object_attributes 表中的 candidate 状态为 confirmed
    op.execute("""
        UPDATE knowledge_object_attributes 
        SET status = 'confirmed' 
        WHERE status = 'candidate'
    """)
    
    # 更新 knowledge_relations 表中的 candidate 状态为 confirmed
    op.execute("""
        UPDATE knowledge_relations 
        SET status = 'confirmed' 
        WHERE status = 'candidate'
    """)
    
    # 更新 knowledge_flows 表中的 candidate 状态为 confirmed
    op.execute("""
        UPDATE knowledge_flows 
        SET status = 'confirmed' 
        WHERE status = 'candidate'
    """)
    
    # 删除 knowledge_review_items 表
    op.drop_table('knowledge_review_items')


def downgrade():
    """
    回滚操作：
    1. 重新创建 knowledge_review_items 表
    2. 注意：无法恢复之前的 candidate 状态数据
    """
    
    # 重新创建 knowledge_review_items 表
    op.create_table(
        'knowledge_review_items',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('project_id', sa.Integer(), nullable=False),
        sa.Column('job_id', sa.Integer(), nullable=False),
        sa.Column('knowledge_type', sa.String(length=32), nullable=False),
        sa.Column('candidate_payload_json', sa.JSON(), nullable=True),
        sa.Column('conflict_type', sa.String(length=64), nullable=True),
        sa.Column('reason', sa.Text(), nullable=True),
        sa.Column('resolution_status', sa.String(length=32), nullable=False, server_default='open'),
        sa.Column('resolved_payload_json', sa.JSON(), nullable=True),
        sa.Column('resolved_by', sa.Integer(), nullable=True),
        sa.Column('resolved_at', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.text('CURRENT_TIMESTAMP')),
        sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['job_id'], ['knowledge_extraction_jobs.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['resolved_by'], ['users.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id')
    )
    
    # 创建索引
    op.create_index('ix_knowledge_review_items_project_id', 'knowledge_review_items', ['project_id'])
    op.create_index('ix_knowledge_review_items_job_id', 'knowledge_review_items', ['job_id'])
    op.create_index('ix_knowledge_review_items_knowledge_type', 'knowledge_review_items', ['knowledge_type'])
    op.create_index('ix_knowledge_review_items_conflict_type', 'knowledge_review_items', ['conflict_type'])
    op.create_index('ix_knowledge_review_items_resolution_status', 'knowledge_review_items', ['resolution_status'])
