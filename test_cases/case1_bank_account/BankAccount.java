public class BankAccount {
    private int balance;

    public BankAccount(int openingBalance) {
        if (openingBalance < 0) {
            throw new IllegalArgumentException("余额不能为负数");
        }
        balance = openingBalance;
    }

    public void deposit(int amount) {
        // MISSING_PART: 拒绝非正数金额，并增加余额。
    }

    public int getBalance() {
        return balance;
    }
}
