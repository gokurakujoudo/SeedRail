import { PublicationControl } from './publication_control'
import React from 'react'
import { ArrowLeft, FileCode2, History } from 'lucide-react'
import { useConfigDesk } from './use_config_desk'
import { FileBrowser } from './file_browser'
import { TemplateActions } from './template_actions'
import { SourcePanel } from './source_panel'
import { VersionShelf } from './version_shelf'
import { ReviewWorkspace } from './review_workspace'
import './config_styles.css'
import './review_styles.css'
import './folder_styles.css'
import './version_styles.css'

export function ConfigWorkspace() {
  const d = useConfigDesk()
  return (
    <section className="configDesk">
      {d.error && (
        <p role="alert" className="notice">
          {d.error}
        </p>
      )}
      {d.notice && (
        <p role="status" className="notice">
          {d.notice}
        </p>
      )}
      {d.reviewPage !== undefined ? (
        <ReviewWorkspace desk={d} />
      ) : d.page === 'files' || !d.file ? (
        <FileBrowser desk={d} />
      ) : (
        <>
          <div className="configLine">
            <button className="quiet" disabled={d.busy} onClick={() => d.showFiles(d.file?.folder_id ?? '')}>
              <ArrowLeft size={16} />
              模板文件
            </button>
            <h2>{d.template}.lclcfg</h2>
            {d.file && d.graph && (
              <PublicationControl key={[d.template, d.file.sequence, d.file.stamp, d.file.head].join('/')} desk={d} />
            )}
            {d.page === 'source' ? (
              <>
                <button
                  disabled={d.busy || !d.file || (!d.rows.length && !d.opened)}
                  onClick={() => d.changePage('history')}
                >
                  <History size={16} />
                  版本与比较
                </button>
                <TemplateActions desk={d} />
                {d.linkedReview ? (
                  <button onClick={() => d.openReview(d.linkedReview!.pr)}>查看 PR #{d.linkedReview.pr}</button>
                ) : (
                  d.mine && (
                    <button
                      className="primary"
                      disabled={d.busy || d.dirty || d.stale}
                      onClick={() => d.openReview('new')}
                    >
                      发起 PR
                    </button>
                  )
                )}
              </>
            ) : (
              <button disabled={d.busy} onClick={() => d.changePage('source')}>
                <FileCode2 size={16} />
                返回源码
              </button>
            )}
          </div>
          {d.stale && (
            <div role="alert" className="configLine">
              支线已更新或已删除，已保留本页内容。
              {d.selected && (
                <>
                  <button
                    disabled={d.busy}
                    onClick={() => d.runAction(() => d.compareVersions(d.selected!.version, ''))}
                  >
                    对比最新草稿
                  </button>
                  <button
                    disabled={d.busy}
                    onClick={() =>
                      d.leaveEditor() &&
                      d.runAction(async () => d.openVersion(d.template, await d.readVersion(d.selected!)))
                    }
                  >
                    重新载入
                  </button>
                </>
              )}
            </div>
          )}
          {d.page === 'history' ? (
            <VersionShelf desk={d} />
          ) : d.opened ? (
            <SourcePanel key={d.opened.version} desk={d} />
          ) : (
            <section className="card blankConfig">
              <h2>暂无可查看的版本</h2>
              <p>请刷新模板列表后重新打开文件。</p>
            </section>
          )}
        </>
      )}
    </section>
  )
}
