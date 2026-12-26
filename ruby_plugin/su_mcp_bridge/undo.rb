module SUMCPBridge
  # Makes one command one undo step.
  #
  # Many commands are built from others (changing a window erases the wall, builds it
  # again and cuts its openings). SketchUp cannot nest operations: starting a second one
  # closes the first, so Undo would take back only the last piece. Here only the outermost
  # start and finish reach SketchUp, and a failure inside undoes the whole command.
  module Undo
    class << self
      def start(name)
        @depth = @depth.to_i + 1
        return unless @depth == 1
        @failed = false
        Sketchup.active_model.start_operation(name, true)
      end

      def commit
        finish(false)
      end

      def abort
        finish(true)
      end

      # Runs the block as one undo step. An exception or a result with "error" undoes it.
      def step(name)
        start(name)
        level = @depth
        begin
          result = yield
        rescue StandardError
          @depth = level
          finish(true)
          raise
        end
        @depth = level
        finish(result.is_a?(Hash) && !result["error"].nil?)
        result
      end

      private

      def finish(failed)
        return if @depth.to_i.zero?
        @failed ||= failed
        @depth -= 1
        return unless @depth.zero?
        model = Sketchup.active_model
        @failed ? model.abort_operation : model.commit_operation
      end
    end
  end
end
